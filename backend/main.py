from collections import OrderedDict
from contextlib import asynccontextmanager
import asyncio
from datetime import datetime, timezone
import importlib.util
import logging
import math
import os
import re
import threading

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
import numpy as np
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session
from database import SessionLocal
from embeddings import load_model
from integrations.meko_client import (
    MekoMCPClient,
    MekoSettings,
    MekoUnavailable,
    extract_conversation_id,
    extract_search_hits,
    parse_approved_memory_text,
)
from integrations.meko_outbox import enqueue_approved_learning, process_one as process_meko_outbox_one
from duplicate_memory import find_memory_match, lock_memory_creation
from privacy import (
    PUBLIC_TICKET_MEMORY_PROBLEM_NOTICE,
    find_sensitive_categories,
    public_memory_title,
    redact_sensitive_text,
)

from agents.cloud_ai_client import AIClientRouter
from agents.memory_retrieval_agent import MemoryRetrievalAgent
from agents.ollama_client import OllamaClient, is_ollama_enabled
from agents.orchestrator import MEMORAOrchestrator
from agents.solution_agent import SolutionAgent
from agents.ticket_analysis_agent import TicketAnalysisAgent
from agents.verification_agent import VerificationAgent
from models import (
    AgentActivity,
    CollectiveMemory,
    MemoryAudit,
    MekoMemoryOutbox,
    SecurityAuditLog,
    Solution,
    Ticket,
    User,
)
from security import (
    REVIEW_ALLOWED_ROLES,
    ROLES,
    TICKET_STAFF_ROLES,
    create_access_token,
    enforce_rate_limit,
    get_current_user,
    get_db,
    hash_password,
    log_security_event,
    require_roles,
    verify_password,
)

# --------------------------------------------------
# LOGGING & CONFIGURATION
# --------------------------------------------------

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("memora.api")

DUPLICATE_PROBLEM_THRESHOLD = 0.85
_EMBEDDINGS_REQUESTED = os.getenv("MEMORA_EMBEDDINGS_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
EMBEDDINGS_ENABLED = _EMBEDDINGS_REQUESTED and importlib.util.find_spec("fastembed") is not None
if _EMBEDDINGS_REQUESTED and not EMBEDDINGS_ENABLED:
    logger.warning("fastembed is not installed; semantic embeddings are disabled.")
EMBEDDING_MODEL_NAME = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/all-MiniLM-L6-v2",
)
EMBEDDING_CACHE_MAX = 512

_embedding_model = None
_embedding_model_lock = threading.Lock()
_embedding_cache: OrderedDict[str, list[float]] = OrderedDict()
_embedding_cache_lock = threading.Lock()


def get_embedding_model():
    """Lazily load and cache FastEmbed ONNX model only when embeddings are enabled."""
    if not EMBEDDINGS_ENABLED:
        raise RuntimeError("Embeddings are disabled in this deployment.")
    global _embedding_model
    if _embedding_model is None:
        with _embedding_model_lock:
            if _embedding_model is None:
                logger.info("Loading FastEmbed embedding model: %s", EMBEDDING_MODEL_NAME)
                _embedding_model = load_model(EMBEDDING_MODEL_NAME)
                logger.info("Embedding model loaded successfully.")
    return _embedding_model


def generate_embedding(text_content: str) -> list[float] | None:
    """Generate an embedding when enabled; otherwise fall back safely to None."""
    if not EMBEDDINGS_ENABLED:
        return None
    normalized = MemoryRetrievalAgent.normalize_text(text_content)
    with _embedding_cache_lock:
        cached = _embedding_cache.get(normalized)
        if cached is not None:
            _embedding_cache.move_to_end(normalized)
            return cached

    try:
        model = get_embedding_model()
        embedding = model.encode(normalized, normalize_embeddings=True).tolist()
    except Exception as exc:
        logger.warning("Embedding generation failed (%s); falling back.", type(exc).__name__)
        return None

    with _embedding_cache_lock:
        _embedding_cache[normalized] = embedding
        if len(_embedding_cache) > EMBEDDING_CACHE_MAX:
            _embedding_cache.popitem(last=False)

    return embedding


def calculate_similarity(embedding1, embedding2) -> float:
    """Compute cosine similarity safely between two normalized embedding vectors."""
    if embedding1 is None or embedding2 is None:
        raise ValueError("Embedding is unavailable.")
    vector1 = np.array(embedding1, dtype=np.float32)
    vector2 = np.array(embedding2, dtype=np.float32)

    if vector1.ndim != 1 or vector2.ndim != 1 or vector1.shape != vector2.shape:
        raise ValueError("Embedding dimensions do not match.")

    norm1 = float(np.linalg.norm(vector1))
    norm2 = float(np.linalg.norm(vector2))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0

    score = float(np.dot(vector1, vector2) / (norm1 * norm2))
    return max(-1.0, min(1.0, score))


# --------------------------------------------------
# AGENTS & ORCHESTRATOR
# --------------------------------------------------

memory_agent = MemoryRetrievalAgent(
    generate_embedding=generate_embedding,
    calculate_similarity=calculate_similarity,
    threshold=0.75,
)
ollama_client = OllamaClient()
ai_client = AIClientRouter(ollama_client=ollama_client)
ticket_analysis_agent = TicketAnalysisAgent(ollama_client=ai_client)
solution_agent = SolutionAgent(ollama_client=ai_client)
verification_agent = VerificationAgent()
meko_settings = MekoSettings.from_env()
meko_client = MekoMCPClient(meko_settings)

orchestrator = MEMORAOrchestrator(
    ticket_analysis_agent=ticket_analysis_agent,
    memory_retrieval_agent=memory_agent,
    solution_agent=solution_agent,
    verification_agent=verification_agent,
    meko_client=meko_client,
)


# --------------------------------------------------
# APP LIFESPAN & MIDDLEWARE
# --------------------------------------------------

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Warm the embedding model; schema changes are an explicit operator action."""
    if EMBEDDINGS_ENABLED and os.getenv("MEMORA_SKIP_MODEL_WARMUP", "0") != "1":
        def _warmup_model():
            try:
                get_embedding_model()
            except Exception as exc:
                logger.warning("Embedding model warmup deferred: %s", exc)

        threading.Thread(target=_warmup_model, daemon=True).start()

    worker_task = None
    if meko_settings.configured:
        async def run_outbox_worker():
            while True:
                try:
                    def process_one_row():
                        db = SessionLocal()
                        try:
                            return process_meko_outbox_one(db, meko_client)
                        finally:
                            db.close()
                    processed = await asyncio.to_thread(process_one_row)
                except Exception as exc:
                    # An absent outbox table means the explicitly versioned
                    # migration has not been applied; do not fail app startup.
                    logger.warning("Meko outbox worker deferred (%s).", type(exc).__name__)
                    processed = False
                await asyncio.sleep(2 if processed else 10)

        worker_task = asyncio.create_task(run_outbox_worker(), name="meko-outbox-worker")
    try:
        yield
    finally:
        if worker_task:
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass


_runtime_env = os.getenv("MEMORA_ENV", "development").strip().lower()
_is_production = _runtime_env == "production"

app = FastAPI(
    title="MEMORA AI",
    description="Collective Intelligence for AI Support",
    version="3.0.0",
    lifespan=lifespan,
    docs_url=None if _is_production else "/docs",
    redoc_url=None if _is_production else "/redoc",
    openapi_url=None if _is_production else "/openapi.json",
)

_configured_cors_origins = os.getenv("CORS_ORIGINS")
if _runtime_env == "production" and not _configured_cors_origins:
    raise RuntimeError("Production requires explicit CORS_ORIGINS configuration.")
cors_origins_raw = _configured_cors_origins or "http://localhost:5173,http://127.0.0.1:5173"
cors_origins = [origin.strip() for origin in cors_origins_raw.split(",") if origin.strip()]
if _runtime_env == "production":
    if not cors_origins or "*" in cors_origins:
        raise RuntimeError(
            "Production requires explicit CORS_ORIGINS; wildcard origins are not allowed."
        )

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# --------------------------------------------------
# REQUEST SCHEMAS
# --------------------------------------------------

def _strip_required(value: str, field_name: str, min_len: int) -> str:
    cleaned = (value or "").strip()
    if len(cleaned) < min_len:
        raise ValueError(f"{field_name} must be at least {min_len} non-whitespace characters.")
    return cleaned


class TicketCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(min_length=5, max_length=5000)
    category: str = Field(min_length=1, max_length=100)
    priority: str | None = Field(default=None, max_length=20)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _strip_required(value, "title", 3)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return _strip_required(value, "description", 5)

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str) -> str:
        return _strip_required(value, "category", 1)


class TicketUpdate(BaseModel):
    status: str | None = Field(default=None, max_length=50)
    category: str | None = Field(default=None, max_length=100)
    priority: str | None = Field(default=None, max_length=20)


class MemoryCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    problem_pattern: str = Field(min_length=5, max_length=5000)
    category: str | None = Field(default=None, max_length=100)
    solution: str = Field(min_length=5, max_length=8000)
    confidence: int = Field(default=80, ge=0, le=100)
    verified: bool = False
    confirmed_distinct_memory_ids: list[int] = Field(default_factory=list, max_length=100)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _strip_required(value, "title", 3)

    @field_validator("problem_pattern")
    @classmethod
    def validate_pattern(cls, value: str) -> str:
        return _strip_required(value, "problem_pattern", 5)

    @field_validator("solution")
    @classmethod
    def validate_solution(cls, value: str) -> str:
        return _strip_required(value, "solution", 5)


class TicketFeedback(BaseModel):
    action: str = Field(min_length=1, max_length=20)
    solution_text: str | None = Field(default=None, max_length=8000)
    reason: str | None = Field(default=None, max_length=1000)
    confirmed_distinct_memory_ids: list[int] = Field(default_factory=list, max_length=100)


class UserRegister(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[a-zA-Z0-9_.\-]+$")
    email: str = Field(min_length=5, max_length=150, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str = Field(min_length=2, max_length=150)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        return _strip_required(value, "full_name", 2)


class UserLogin(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=128)


class AdminUserCreate(UserRegister):
    role: str = Field(default="Regular User", max_length=40)


class AdminUserUpdate(BaseModel):
    role: str | None = Field(default=None, max_length=40)
    is_active: bool | None = None


# --------------------------------------------------
# SHARED HELPERS
# --------------------------------------------------

def get_latest_agent_solution(db: Session, ticket_id: int):
    activity = (
        db.query(AgentActivity)
        .filter(
            AgentActivity.ticket_id == ticket_id,
            AgentActivity.agent_name == "Solution Agent",
        )
        .order_by(AgentActivity.id.desc())
        .first()
    )
    if not activity or not isinstance(activity.details, dict):
        return None, None
    return activity.details.get("solution"), activity.details


def get_latest_solution_record(db: Session, ticket_id: int) -> Solution | None:
    return (
        db.query(Solution)
        .filter(Solution.ticket_id == ticket_id)
        .order_by(Solution.id.desc())
        .first()
    )


def ensure_memory_embedding(memory: CollectiveMemory):
    if not MemoryRetrievalAgent._is_valid_embedding(memory.embedding):
        memory_text = MemoryRetrievalAgent.normalize_text(
            f"{memory.title}. {memory.problem_pattern}"
        )
        memory.embedding = generate_embedding(memory_text)
    return memory.embedding


def _content_tokens(text_value: str) -> set[str]:
    stop = {"the", "and", "for", "with", "that", "this", "not", "from", "when", "into"}
    words = re.findall(r"[a-z0-9]{3,}", (text_value or "").lower())
    return {w for w in words if w not in stop}


def _is_safe_duplicate_memory(
    ticket: Ticket,
    memory: CollectiveMemory,
    similarity: float,
) -> bool:
    """Prevent merging distinct problems that only share superficial wording."""
    if similarity < DUPLICATE_PROBLEM_THRESHOLD:
        return False

    ticket_cat = (ticket.category or "").strip().lower()
    mem_cat = (memory.category or "").strip().lower()
    if (
        ticket_cat
        and mem_cat
        and ticket_cat not in {"general support", "other"}
        and mem_cat not in {"general support", "other"}
        and ticket_cat != mem_cat
        and similarity < 0.93
    ):
        return False

    ticket_tokens = _content_tokens(f"{ticket.title} {ticket.description}")
    mem_tokens = _content_tokens(f"{memory.title} {memory.problem_pattern}")
    if ticket_tokens and mem_tokens:
        overlap = len(ticket_tokens & mem_tokens) / max(len(ticket_tokens | mem_tokens), 1)
        if overlap < 0.20 and similarity < 0.92:
            return False

    return True


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at,
    }


def _is_staff_user(user: User | None) -> bool:
    return user is None or user.role in TICKET_STAFF_ROLES


def _serialize_ticket(
    ticket: Ticket,
    latest_solution: Solution | None = None,
    *,
    include_internal: bool = True,
) -> dict:
    return {
        "id": ticket.id,
        "title": ticket.title,
        "description": ticket.description,
        "category": ticket.category,
        "priority": ticket.priority or "Medium",
        "status": ticket.status,
        "matched_memory_id": ticket.matched_memory_id if include_internal else None,
        "created_by": ticket.created_by,
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
        "latest_solution": (
            {
                "id": latest_solution.id,
                "solution_text": latest_solution.solution_text,
                "source": latest_solution.source,
                "similarity_score": latest_solution.similarity_score,
                "generation_method": latest_solution.generation_method,
                "verified": latest_solution.verified,
                "review_status": latest_solution.review_status,
                "rejection_reason": (
                    latest_solution.rejection_reason if include_internal else None
                ),
                "reviewed_at": latest_solution.reviewed_at,
            }
            if latest_solution
            else None
        ),
    }


def _serialize_memory(
    memory: CollectiveMemory,
    similarity_score: float | None = None,
    *,
    include_internal: bool = True,
) -> dict:
    is_ticket_sourced = memory.source_ticket_id is not None
    title = (
        memory.title
        if include_internal
        else public_memory_title(
            memory.category,
            memory.id,
            raw_title=memory.title,
            from_ticket=is_ticket_sourced,
        )
    )
    problem_pattern = (
        memory.problem_pattern
        if include_internal
        else (
            PUBLIC_TICKET_MEMORY_PROBLEM_NOTICE
            if is_ticket_sourced
            else (redact_sensitive_text(memory.problem_pattern) or "")
        )
    )
    solution_value = (
        memory.solution
        if include_internal
        else (redact_sensitive_text(memory.solution) or "")
    )
    payload = {
        "id": memory.id,
        "title": title,
        "problem_pattern": problem_pattern,
        "category": memory.category,
        "solution": solution_value,
        "confidence": memory.confidence,
        "verified": memory.verified,
        "has_embedding": MemoryRetrievalAgent._is_valid_embedding(memory.embedding),
        "source_ticket_id": memory.source_ticket_id if include_internal else None,
        "source": "postgres_fallback",
        "approved_by": memory.approved_by if include_internal else None,
        "usage_count": memory.usage_count or 0,
        "created_at": memory.created_at,
        "updated_at": memory.updated_at,
    }
    if similarity_score is not None:
        payload["similarity_score"] = round(similarity_score, 4)
    return payload


_PUBLIC_ACTIVITY_DETAIL_KEYS = frozenset({
    "category",
    "priority",
    "decision",
    "verified",
    "memory_found",
    "pipeline_status",
    "memory_source",
    "source",
    "requires_investigation",
    "generated",
    "generation_method",
})


def _serialize_activity(activity: AgentActivity, *, include_internal: bool = True) -> dict:
    agent_name = activity.agent_name
    error_message = activity.error_message
    details = activity.details
    if not include_internal:
        if isinstance(agent_name, str) and agent_name.startswith("Human Reviewer ("):
            agent_name = "Human Reviewer"
        if error_message:
            error_message = "Internal processing issue"
        if isinstance(details, dict):
            details = {
                key: value
                for key, value in details.items()
                if key in _PUBLIC_ACTIVITY_DETAIL_KEYS
            }
    return {
        "id": activity.id,
        "ticket_id": activity.ticket_id,
        "agent_name": agent_name,
        "action": activity.action,
        "status": activity.status or "success",
        "duration_ms": activity.duration_ms,
        "error_message": error_message,
        "details": details,
        "created_at": activity.created_at,
    }


def _check_ollama_status(*, include_admin_details: bool = False) -> dict:
    if not is_ollama_enabled():
        info = {
            "enabled": False,
            "reachable": False,
            "model": ollama_client.model,
            "model_available": False,
            "available_models": [],
            "auth_configured": bool(os.getenv("OLLAMA_AUTH_TOKEN", "").strip()),
        }
        return info if include_admin_details else {
            "enabled": False,
            "reachable": False,
            "model": ollama_client.model,
            "model_available": False,
        }
    status_info = ollama_client.check_status(timeout=3.0)
    if include_admin_details:
        return status_info
    return {
        "enabled": status_info["enabled"],
        "reachable": status_info["reachable"],
        "model": status_info["model"],
        "model_available": status_info["model_available"],
    }


def _check_ai_provider_status(*, include_admin_details: bool = False) -> dict:
    info = ai_client.check_status(timeout=3.5)
    if include_admin_details:
        return info
    return {
        "provider": info.get("provider", "none"),
        "mode": info.get("mode", "disabled"),
        "enabled": bool(info.get("enabled")),
        "reachable": bool(info.get("reachable")),
        "model": info.get("model"),
        "model_available": bool(info.get("model_available")),
        "free_only": bool(info.get("free_only", True)),
        "free_verified": bool(info.get("free_verified", False)),
    }


# --------------------------------------------------
# HEALTH & STATUS ENDPOINTS
# --------------------------------------------------

@app.get("/")
def home():
    return {
        "project": "MEMORA AI",
        "version": app.version,
        "message": "Collective intelligence is online!",
    }


@app.get("/api/status")
def api_status():
    return {
        "application": "MEMORA AI",
        "backend": "connected",
        "embedding_model": EMBEDDING_MODEL_NAME if EMBEDDINGS_ENABLED else None,
        "embeddings_enabled": EMBEDDINGS_ENABLED,
        "embeddings_ready": _embedding_model is not None,
        "generation_model": solution_agent.model,
        "ai_provider": _check_ai_provider_status(),
        "ollama": _check_ollama_status(),
        "memory_provider": {
            "primary": "Meko",
            "fallback": "PostgreSQL CollectiveMemory",
            **meko_settings.public_status(),
        },
        "message": "MEMORA AI is ready!",
    }


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {
            "status": "healthy",
            "backend": "running",
            "database": "connected",
            "project": "MEMORA AI",
            "memory_provider": meko_settings.public_status(),
        }
    except Exception as error:
        logger.error("Health check error: %s", error)
        raise HTTPException(status_code=503, detail="Database connection failed")


# --------------------------------------------------
# AUTHENTICATION & USER MANAGEMENT
# --------------------------------------------------

_BOOTSTRAP_LOCK_ID = 0x4D454D4F5241


def acquire_bootstrap_lock(db: Session) -> None:
    """Serialize first-admin initialization across PostgreSQL workers."""
    if db.get_bind().dialect.name == "postgresql":
        # Transaction-scoped advisory lock: a concurrent bootstrap waits, then
        # observes the committed first user before it can pass the empty check.
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": _BOOTSTRAP_LOCK_ID},
        )

@app.get("/api/auth/bootstrap-status")
def bootstrap_status(db: Session = Depends(get_db)):
    user_count = db.query(User).count()
    return {"needs_bootstrap": user_count == 0}


@app.post("/api/auth/bootstrap", status_code=status.HTTP_201_CREATED)
def bootstrap_admin(
    payload: UserRegister,
    db: Session = Depends(get_db),
    _: None = Depends(enforce_rate_limit("auth_bootstrap", max_requests=5, window_seconds=60)),
):
    """Create the initial Administrator account only when the users table is empty."""
    acquire_bootstrap_lock(db)
    if db.query(User).count() > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System is already initialized. Use login or ask an Administrator.",
        )

    admin = User(
        username=payload.username.strip().lower(),
        email=payload.email.strip().lower(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role="Administrator",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)

    log_security_event(
        db=db,
        action="admin_bootstrap",
        event_status="success",
        resource=f"user:{admin.id}",
        user=admin,
    )
    token = create_access_token(admin)
    return {"access_token": token, "token_type": "bearer", "user": _serialize_user(admin)}


@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register_user(
    payload: UserRegister,
    db: Session = Depends(get_db),
    _: None = Depends(enforce_rate_limit("auth_register", max_requests=10, window_seconds=60)),
):
    """Register a new Regular User account."""
    username = payload.username.strip().lower()
    email = payload.email.strip().lower()

    existing = (
        db.query(User)
        .filter(or_(User.username == username, User.email == email))
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already registered.",
        )

    user = User(
        username=username,
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role="Regular User",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    log_security_event(
        db=db,
        action="user_registered",
        event_status="success",
        resource=f"user:{user.id}",
        user=user,
    )
    token = create_access_token(user)
    return {"access_token": token, "token_type": "bearer", "user": _serialize_user(user)}


@app.post("/api/auth/login")
def login_user(
    payload: UserLogin,
    db: Session = Depends(get_db),
    _: None = Depends(enforce_rate_limit("auth_login", max_requests=15, window_seconds=60)),
):
    """Authenticate user with username or email and return a JWT token."""
    identifier = payload.username.strip().lower()
    user = (
        db.query(User)
        .filter(or_(User.username == identifier, User.email == identifier))
        .first()
    )
    if not user or not verify_password(payload.password, user.password_hash):
        log_security_event(
            db=db,
            action="login_failed",
            event_status="denied",
            resource="auth",
            username=identifier,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if not user.is_active:
        log_security_event(
            db=db,
            action="login_inactive_blocked",
            event_status="denied",
            resource=f"user:{user.id}",
            user=user,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled.",
        )

    log_security_event(
        db=db,
        action="login_success",
        event_status="success",
        resource=f"user:{user.id}",
        user=user,
    )
    token = create_access_token(user)
    return {"access_token": token, "token_type": "bearer", "user": _serialize_user(user)}


@app.get("/api/auth/me")
def get_me(current_user: User = Depends(get_current_user)):
    return _serialize_user(current_user)


@app.get("/api/admin/users")
def list_users(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles("Administrator")),
):
    users = db.query(User).order_by(User.id.asc()).all()
    return [_serialize_user(u) for u in users]


@app.post("/api/admin/users", status_code=status.HTTP_201_CREATED)
def admin_create_user(
    payload: AdminUserCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("Administrator")),
):
    if payload.role not in ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of: {', '.join(ROLES)}")

    username = payload.username.strip().lower()
    email = payload.email.strip().lower()
    if db.query(User).filter(or_(User.username == username, User.email == email)).first():
        raise HTTPException(status_code=409, detail="Username or email already exists.")

    new_user = User(
        username=username,
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    log_security_event(
        db=db,
        action="admin_created_user",
        event_status="success",
        resource=f"user:{new_user.id}",
        user=admin,
        details={"created_username": new_user.username, "role": new_user.role},
    )
    return _serialize_user(new_user)


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(
    user_id: int,
    payload: AdminUserUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("Administrator")),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    if target.id == admin.id and payload.is_active is False:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own account.")

    if target.id == admin.id and payload.role and payload.role != "Administrator":
        raise HTTPException(status_code=400, detail="Cannot demote your own Administrator role.")

    if payload.role is not None:
        if payload.role not in ROLES:
            raise HTTPException(status_code=400, detail=f"Invalid role: {payload.role}")
        target.role = payload.role

    if payload.is_active is not None:
        target.is_active = payload.is_active

    db.commit()
    db.refresh(target)

    log_security_event(
        db=db,
        action="admin_updated_user",
        event_status="success",
        resource=f"user:{target.id}",
        user=admin,
        details={"role": target.role, "is_active": target.is_active},
    )
    return _serialize_user(target)


@app.get("/api/admin/config")
def get_system_config(
    _user: User = Depends(require_roles("Administrator", "Reviewer", "Support Agent")),
):
    return {
        "embedding_model": EMBEDDING_MODEL_NAME if EMBEDDINGS_ENABLED else None,
        "embeddings_enabled": EMBEDDINGS_ENABLED,
        "embeddings_ready": _embedding_model is not None,
        "generation_model": solution_agent.model,
        "ollama_timeout_seconds": solution_agent.timeout,
        "ai_provider": _check_ai_provider_status(include_admin_details=True),
        "ollama": _check_ollama_status(include_admin_details=True),
        "retrieval_threshold": memory_agent.threshold,
        "verification_threshold": 0.78,
        "duplicate_problem_threshold": DUPLICATE_PROBLEM_THRESHOLD,
        "memory_provider": {
            "primary": "Meko",
            "fallback": "PostgreSQL CollectiveMemory",
            **meko_settings.public_status(),
        },
        "roles": list(ROLES),
    }


@app.get("/api/integrations/meko/status")
def get_meko_integration_status(
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles("Administrator", "Reviewer", "Support Agent")),
    _: None = Depends(enforce_rate_limit("meko_status", max_requests=20, window_seconds=60)),
):
    queue = {"available": True, "pending": 0, "retry": 0, "failed": 0,
             "succeeded": 0, "shared": 0}
    try:
        for name in ("pending", "retry", "failed", "succeeded"):
            queue[name] = db.query(MekoMemoryOutbox).filter(
                MekoMemoryOutbox.status == name
            ).count()
        queue["shared"] = db.query(MekoMemoryOutbox).filter(
            MekoMemoryOutbox.status == "succeeded",
            MekoMemoryOutbox.shared.is_(True),
        ).count()
    except Exception:
        db.rollback()
        queue["available"] = False
    connection = {"checked": False, "connected": None, "available_tools": [],
                  "discoverable": None, "datapack_verified": None}
    if meko_settings.configured:
        connection["checked"] = True
        try:
            tools = meko_client.discover_tools()
            names = {tool["name"] for tool in tools}
            connection["available_tools"] = sorted(names.intersection({
                "context_search", "knowledgebase_search", "memory_add",
                "memory_search", "memory_promote", "conversation_create",
                "conversation_add_message", "datapack_describe",
            }))
            # Discovery establishes tool availability only. Verifying a datapack
            # requires a separate operation and must not create conversations on GET.
            connection["discoverable"] = True
        except Exception as exc:
            connection["discoverable"] = False
            connection["error"] = type(exc).__name__
    status_payload = dict(meko_settings.public_status())
    if getattr(meko_settings, "datapack_id", None):
        status_payload["datapack_id"] = meko_settings.datapack_id
    return {
        **status_payload,
        "primary_memory_provider": "Meko",
        "fallback_memory_provider": "PostgreSQL CollectiveMemory",
        "queue": queue,
        "promotion_enabled": meko_settings.promote_approved_memories,
        "connection": connection,
    }


@app.get("/api/admin/audit-logs")
def get_security_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles("Administrator")),
):
    rows = (
        db.query(SecurityAuditLog)
        .order_by(SecurityAuditLog.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [
        {
            "id": row.id,
            "user_id": row.user_id,
            "username": row.username,
            "action": row.action,
            "resource": row.resource,
            "status": row.status,
            "details": row.details,
            "created_at": row.created_at,
        }
        for row in rows
    ]


# --------------------------------------------------
# TICKET ENDPOINTS
# --------------------------------------------------

@app.post("/api/tickets")
def create_ticket(
    ticket: TicketCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(enforce_rate_limit("create_ticket", max_requests=30, window_seconds=60)),
):
    try:
        orchestrator_result = orchestrator.process_ticket(
            title=ticket.title.strip(),
            description=ticket.description.strip(),
            category=ticket.category.strip(),
            priority=ticket.priority,
            db=db,
        )

        analysis_result = orchestrator_result["ticket_analysis"]
        solution_result = orchestrator_result["solution_details"]
        verification_result = orchestrator_result["verification"]
        matched_memory_id = orchestrator_result.get("matched_memory_id")

        if (
            verification_result["decision"] == "needs_human_review"
            or verification_result["verified"] is False
        ):
            ticket_status = "needs_human_review"
        else:
            ticket_status = "open"

        final_priority = analysis_result.get("priority", "Medium")
        if ticket.priority and ticket.priority in {"Low", "Medium", "High", "Critical"}:
            # Respect user's explicit priority selection while preserving analysis trace
            final_priority = ticket.priority

        new_ticket = Ticket(
            title=ticket.title.strip(),
            description=ticket.description.strip(),
            category=analysis_result["category"],
            priority=final_priority,
            status=ticket_status,
            matched_memory_id=matched_memory_id,
            created_by=current_user.id,
        )
        db.add(new_ticket)
        db.flush()

        # Persist initial Solution record
        is_verified_memory = verification_result["verified"] is True
        solution_record = Solution(
            ticket_id=new_ticket.id,
            solution_text=orchestrator_result["suggested_solution"],
            source=orchestrator_result["solution_source"],
            similarity_score=orchestrator_result["similarity_score"],
            generation_method=orchestrator_result.get("generation_method"),
            verified=is_verified_memory,
            review_status="approved" if is_verified_memory else "pending",
        )
        db.add(solution_record)

        # Track collective memory reuse when verified match was recommended
        if matched_memory_id and is_verified_memory:
            mem = db.query(CollectiveMemory).filter(CollectiveMemory.id == matched_memory_id).first()
            if mem:
                mem.usage_count = (mem.usage_count or 0) + 1
                db.add(
                    MemoryAudit(
                        memory_id=mem.id,
                        ticket_id=new_ticket.id,
                        action="reused",
                        similarity_score=orchestrator_result["similarity_score"],
                        actor_id=current_user.id,
                        actor_name=current_user.username,
                        notes="Verified memory automatically recommended for incoming ticket.",
                    )
                )

        # Record per-agent activities + orchestrator summary
        activity_records = [
            AgentActivity(
                ticket_id=new_ticket.id,
                agent_name=run["agent_name"],
                action=run["action"],
                status=run["status"],
                duration_ms=run["duration_ms"],
                error_message=run["error_message"],
                details=run["details"],
            )
            for run in orchestrator_result["agent_runs"]
        ]
        activity_records.append(
            AgentActivity(
                ticket_id=new_ticket.id,
                agent_name="MEMORA Orchestrator",
                action="ticket_processing_completed",
                status="warning" if orchestrator_result["pipeline_status"] != "completed" else "success",
                duration_ms=orchestrator_result["total_duration_ms"],
                details={
                    "decision": verification_result["decision"],
                    "verified": verification_result["verified"],
                    "memory_found": orchestrator_result["memory_found"],
                    "pipeline_status": orchestrator_result["pipeline_status"],
                },
            )
        )
        db.add_all(activity_records)
        db.commit()
        db.refresh(new_ticket)

        is_staff = _is_staff_user(current_user)
        public_solution_details = (
            solution_result
            if is_staff
            else {
                key: value
                for key, value in solution_result.items()
                if key not in {"error", "validation", "previously_attempted_actions"}
            }
        )
        return {
            "message": "Ticket created successfully",
            "ticket_id": new_ticket.id,
            "title": new_ticket.title,
            "category": new_ticket.category,
            "priority": new_ticket.priority,
            "status": new_ticket.status,
            "memory_found": orchestrator_result["memory_found"],
            "matched_memory_id": matched_memory_id if (is_verified_memory or is_staff) else None,
            "meko_memory_id": orchestrator_result.get("meko_memory_id") if is_staff else None,
            "memory_source": orchestrator_result.get("memory_source", "postgres_fallback"),
            "meko_status": orchestrator_result.get("meko_status", "disabled") if is_staff else None,
            "knowledge_base_hits": orchestrator_result.get("knowledge_base_hits", 0) if is_staff else 0,
            "matched_memory_title": (
                orchestrator_result["matched_memory_title"]
                if is_staff
                else (
                    public_memory_title(
                        new_ticket.category,
                        matched_memory_id,
                        raw_title=orchestrator_result["matched_memory_title"],
                        from_ticket=True,
                    )
                    if is_verified_memory
                    else None
                )
            ),
            "similarity_score": orchestrator_result["similarity_score"],
            "similarity_score_kind": orchestrator_result.get("similarity_score_kind"),
            "text_search_rank": orchestrator_result.get("text_search_rank"),
            "suggested_solution": (
                orchestrator_result["suggested_solution"]
                if is_staff
                else redact_sensitive_text(orchestrator_result["suggested_solution"])
            ),
            "solution_source": orchestrator_result["solution_source"],
            "solution_details": public_solution_details,
            "ticket_analysis": analysis_result,
            "verification": verification_result,
            "agent_runs": [
                {
                    "agent_name": run["agent_name"],
                    "action": run["action"],
                    "status": run["status"],
                    "duration_ms": run["duration_ms"],
                    "error_message": (
                        run["error_message"]
                        if is_staff
                        else ("Internal processing issue" if run["error_message"] else None)
                    ),
                }
                for run in orchestrator_result["agent_runs"]
            ],
            "total_duration_ms": orchestrator_result["total_duration_ms"],
        }

    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        logger.exception("MEMORA AI Orchestrator Error: %s", error)
        raise HTTPException(status_code=500, detail="Could not create ticket")


@app.get("/api/tickets")
def get_tickets(
    response: Response,
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = None,
    priority: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Ticket)

    if current_user.role not in TICKET_STAFF_ROLES:
        query = query.filter(Ticket.created_by == current_user.id)

    if q and q.strip():
        term = f"%{q.strip()}%"
        filters = [Ticket.title.ilike(term), Ticket.description.ilike(term)]
        if q.strip().isdigit():
            filters.append(Ticket.id == int(q.strip()))
        query = query.filter(or_(*filters))

    if status_filter and status_filter != "all":
        query = query.filter(Ticket.status == status_filter)
    if category and category != "all":
        query = query.filter(Ticket.category == category)
    if priority and priority != "all":
        query = query.filter(Ticket.priority == priority)

    total = query.count()
    response.headers["X-Total-Count"] = str(total)

    tickets = query.order_by(Ticket.id.desc()).offset(offset).limit(limit).all()
    if not tickets:
        return []

    ticket_ids = [t.id for t in tickets]
    solutions = (
        db.query(Solution)
        .filter(Solution.ticket_id.in_(ticket_ids))
        .order_by(Solution.id.desc())
        .all()
    )
    latest_by_ticket: dict[int, Solution] = {}
    for sol in solutions:
        if sol.ticket_id not in latest_by_ticket:
            latest_by_ticket[sol.ticket_id] = sol

    is_staff = _is_staff_user(current_user)
    return [_serialize_ticket(t, latest_by_ticket.get(t.id), include_internal=is_staff) for t in tickets]


@app.get("/api/tickets/{ticket_id}")
def get_ticket_detail(
    ticket_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    is_staff = _is_staff_user(current_user)
    if not is_staff and ticket.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied for this ticket")

    latest_solution = get_latest_solution_record(db, ticket.id)
    agent_solution_text, agent_solution_details = get_latest_agent_solution(db, ticket.id)

    matched_memory = None
    if ticket.matched_memory_id:
        mem = (
            db.query(CollectiveMemory)
            .filter(CollectiveMemory.id == ticket.matched_memory_id)
            .first()
        )
        if mem and (is_staff or mem.verified):
            matched_memory = {
                "id": mem.id,
                "title": (
                    mem.title
                    if is_staff
                    else public_memory_title(
                        mem.category,
                        mem.id,
                        raw_title=mem.title,
                        from_ticket=mem.source_ticket_id is not None,
                    )
                ),
                "category": mem.category,
                "confidence": mem.confidence,
                "verified": mem.verified,
            }

    activities = (
        db.query(AgentActivity)
        .filter(AgentActivity.ticket_id == ticket.id)
        .order_by(AgentActivity.id.asc())
        .all()
    )

    data = _serialize_ticket(ticket, latest_solution, include_internal=is_staff)
    data["matched_memory"] = matched_memory
    data["agent_solution_text"] = (
        agent_solution_text if is_staff else redact_sensitive_text(agent_solution_text)
    )
    data["agent_solution_details"] = agent_solution_details if is_staff else None
    data["activities"] = [_serialize_activity(a, include_internal=is_staff) for a in activities]
    return data


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(
    ticket_id: int,
    payload: TicketUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    is_staff = current_user.role in TICKET_STAFF_ROLES
    if not is_staff and ticket.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied for this ticket")

    if payload.status is not None:
        allowed_statuses = {"open", "resolved", "needs_human_review", "closed"}
        if payload.status not in allowed_statuses:
            raise HTTPException(status_code=400, detail="Invalid ticket status.")
        if not is_staff and payload.status not in {"resolved", "closed"}:
            raise HTTPException(
                status_code=403,
                detail="Only support staff can set that status.",
            )
        # Prevent non-reviewers from resolving a ticket that has no verified solution
        if payload.status == "resolved":
            latest_sol = get_latest_solution_record(db, ticket.id)
            if not latest_sol or not latest_sol.verified:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot mark ticket resolved without a verified solution.",
                )
        ticket.status = payload.status

    if payload.category is not None:
        if not is_staff:
            raise HTTPException(status_code=403, detail="Only support staff can change category.")
        ticket.category = payload.category.strip()

    if payload.priority is not None:
        if not is_staff:
            raise HTTPException(status_code=403, detail="Only support staff can change priority.")
        if payload.priority not in {"Low", "Medium", "High", "Critical"}:
            raise HTTPException(status_code=400, detail="Priority must be Low, Medium, High, or Critical.")
        ticket.priority = payload.priority

    db.commit()
    db.refresh(ticket)
    return _serialize_ticket(ticket, get_latest_solution_record(db, ticket.id), include_internal=is_staff)


@app.get("/api/tickets/{ticket_id}/activities")
def get_ticket_activities(
    ticket_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    is_staff = _is_staff_user(current_user)
    if not is_staff and ticket.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied for this ticket")

    activities = (
        db.query(AgentActivity)
        .filter(AgentActivity.ticket_id == ticket_id)
        .order_by(AgentActivity.id.asc())
        .all()
    )
    return {
        "ticket_id": ticket_id,
        "total_activities": len(activities),
        "activities": [_serialize_activity(a, include_internal=is_staff) for a in activities],
    }


# --------------------------------------------------
# COLLECTIVE MEMORY ENDPOINTS
# --------------------------------------------------

def resolve_collective_memory(db, *, category, title, problem, solution, confirmed_ids):
    try:
        existing, review_ids, reason = find_memory_match(
            db, category=category, title=title, problem=problem, solution=solution,
            search=memory_agent.retrieve_text_memory, confirmed_ids=confirmed_ids,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail='Memory matching is unavailable.') from exc
    if reason:
        raise HTTPException(status_code=409, detail={
            'reason': reason, 'memory_ids': review_ids,
            'message': 'Review the existing memories before approving this memory.',
        })
    return existing


@app.post("/api/memories")
def create_memory(
    memory: MemoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("Administrator", "Reviewer", "Support Agent")),
):
    if memory.verified and current_user.role not in REVIEW_ALLOWED_ROLES:
        log_security_event(
            db=db,
            action="unauthorized_memory_verification_attempt",
            event_status="denied",
            resource="collective_memories",
            user=current_user,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Reviewers or Administrators can mark a memory verified.",
        )

    try:
        if memory.verified:
            sensitive = find_sensitive_categories(
                f"{memory.title}\n{memory.problem_pattern}\n{memory.solution}"
            )
            if sensitive:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Remove sensitive personal information or credentials "
                        f"({', '.join(sensitive)}) before saving a verified shared memory."
                    ),
                )
        existing = None
        if memory.verified:
            existing = resolve_collective_memory(
                db, category=memory.category, title=memory.title, problem=memory.problem_pattern,
                solution=memory.solution, confirmed_ids=memory.confirmed_distinct_memory_ids,
            )
        else:
            lock_memory_creation(db)
        memory_text = MemoryRetrievalAgent.normalize_text(
            f"{memory.title}. {memory.problem_pattern}"
        )
        memory_embedding = generate_embedding(memory_text)

        new_memory = existing or CollectiveMemory(
            title=memory.title.strip(),
            problem_pattern=memory.problem_pattern.strip(),
            category=memory.category.strip() if memory.category else None,
            solution=memory.solution.strip(),
            confidence=memory.confidence,
            verified=bool(memory.verified and current_user.role in REVIEW_ALLOWED_ROLES),
            embedding=memory_embedding,
            approved_by=current_user.id if memory.verified else None,
        )
        if not existing:
            db.add(new_memory)
        db.flush()

        db.add(
            MemoryAudit(
                memory_id=new_memory.id,
                action="manual_reused" if existing else "manual_create",
                new_solution=new_memory.solution,
                new_confidence=new_memory.confidence,
                actor_id=current_user.id,
                actor_name=current_user.username,
                notes=f"Created manually (verified={new_memory.verified}).",
            )
        )
        db.commit()
        db.refresh(new_memory)

        return {
            "message": "Collective memory saved successfully",
            "memory_id": new_memory.id,
            "title": new_memory.title,
            "category": new_memory.category,
            "verified": new_memory.verified,
            "has_embedding": new_memory.embedding is not None,
            "embedding_dimensions": len(memory_embedding) if memory_embedding is not None else 0,
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        logger.exception("Create memory error: %s", error)
        raise HTTPException(status_code=500, detail="Could not save collective memory")


@app.get("/api/memories")
def get_memories(
    response: Response,
    verified: bool | None = None,
    category: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_staff = _is_staff_user(current_user)
    query = db.query(CollectiveMemory)
    if not is_staff:
        query = query.filter(CollectiveMemory.verified.is_(True))
    elif verified is not None:
        query = query.filter(CollectiveMemory.verified.is_(verified))
    if category and category != "all":
        query = query.filter(CollectiveMemory.category == category)

    response.headers["X-Total-Count"] = str(query.count())
    memories = (
        query.order_by(CollectiveMemory.id.desc()).offset(offset).limit(limit).all()
    )
    return [_serialize_memory(m, include_internal=is_staff) for m in memories]


@app.get("/api/memories/search")
def search_memories(
    q: str,
    limit: int = Query(default=5, ge=1, le=20),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    try:
        is_staff = _is_staff_user(_user)
        query = MemoryRetrievalAgent.normalize_text(q)
        if not query:
            raise HTTPException(status_code=400, detail="Search query cannot be empty")
        if len(query) > 1000:
            raise HTTPException(status_code=400, detail="Search query is too long")

        if meko_settings.configured:
            try:
                meko_query = redact_sensitive_text(query) or query
                mcp_result = meko_client.context_search(meko_query, limit=limit)
                meko_hits = extract_search_hits(mcp_result, "memory")
                def to_meko_results(hits):
                    mapped = []
                    for hit in hits:
                        if not hit.get("verified") or not hit.get("id") or not str(hit.get("solution") or "").strip():
                            continue
                        metadata = hit.get("metadata") or {}
                        try:
                            score = float(hit.get("score"))
                        except (TypeError, ValueError):
                            score = None
                        raw_title = hit.get("title") or "Approved Meko memory"
                        raw_problem = hit.get("problem_pattern") or metadata.get("problem_pattern") or ""
                        raw_solution = hit.get("solution")
                        is_ticket_sourced = bool(
                            metadata.get("source_ticket_id") is not None
                            or metadata.get("from_ticket")
                            or str(metadata.get("source_key") or "").startswith("memora-ticket-")
                        )
                        mapped.append({
                            "id": f"meko:{hit['id']}",
                            "title": (
                                raw_title
                                if is_staff
                                else public_memory_title(
                                    metadata.get("category"),
                                    hit["id"],
                                    raw_title=raw_title,
                                    from_ticket=is_ticket_sourced,
                                )
                            ),
                            "problem_pattern": (
                                raw_problem
                                if is_staff
                                else (
                                    PUBLIC_TICKET_MEMORY_PROBLEM_NOTICE
                                    if is_ticket_sourced
                                    else (redact_sensitive_text(raw_problem) or "")
                                )
                            ),
                            "category": metadata.get("category"),
                            "solution": (
                                raw_solution
                                if is_staff
                                else (redact_sensitive_text(raw_solution) or "")
                            ),
                            "confidence": metadata.get("confidence", 100),
                            "verified": True,
                            "has_embedding": True,
                            "source_ticket_id": metadata.get("source_ticket_id") if is_staff else None,
                            "usage_count": 0,
                            "similarity_score": score,
                            "source": "meko_shared_knowledge" if hit.get("shared") else "meko_memory",
                        })
                    return mapped
                primary_results = to_meko_results(meko_hits)
                if not primary_results:
                    direct_hits = extract_search_hits(
                        meko_client.memory_search(meko_query, limit=limit), "memory"
                    )
                    primary_results = to_meko_results(direct_hits)
                if primary_results:
                    # Preserve Meko's composite relevance order. Its `score`
                    # is not a cosine similarity and must not be re-ranked as one.
                    return primary_results[:limit]
            except MekoUnavailable as exc:
                logger.info("Meko Memory Center search unavailable (%s); using PostgreSQL fallback.", type(exc).__name__)

        if EMBEDDINGS_ENABLED:
            memories = (
                db.query(CollectiveMemory)
                .filter(CollectiveMemory.verified.is_(True))
                .all()
            )
            if not memories:
                return []
            query_embedding = generate_embedding(query)
            if query_embedding is not None:
                results = []
                updated = False
                for memory in memories:
                    had_valid = MemoryRetrievalAgent._is_valid_embedding(memory.embedding)
                    memory_embedding = ensure_memory_embedding(memory)
                    if not had_valid:
                        updated = True
                    if memory_embedding is None:
                        continue
                    try:
                        similarity = calculate_similarity(query_embedding, memory_embedding)
                        if not math.isfinite(similarity):
                            continue
                    except (ValueError, TypeError):
                        continue
                    results.append(_serialize_memory(memory, similarity_score=similarity, include_internal=is_staff))
                if updated:
                    db.commit()
                results.sort(key=lambda item: item["similarity_score"], reverse=True)
                for item in results:
                    item["source"] = "postgres_fallback"
                    item["similarity_score_kind"] = "cosine"
                return results[:limit]

        fallback = memory_agent.retrieve_text_memory(query, db, limit=limit)
        results = []
        for match in fallback.get("matches", []):
            item = _serialize_memory(match["memory"], include_internal=is_staff)
            item["source"] = "postgres_fallback"
            item["similarity_score"] = None
            item["similarity_score_kind"] = (
                "postgres_exact_match"
                if fallback.get("exact_match") and match["memory"].id == fallback["memory"].id
                else "postgres_text_rank"
            )
            item["text_search_rank"] = match["text_search_rank"]
            results.append(item)
        return results

    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        logger.exception("Semantic memory search error: %s", error)
        raise HTTPException(status_code=500, detail="Semantic memory search failed")


@app.get("/api/memories/{memory_id}")
def get_memory_detail(
    memory_id: str,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    is_staff = _is_staff_user(_user)
    if memory_id.startswith("meko:"):
        external_id = memory_id.removeprefix("meko:")
        if not meko_settings.configured:
            raise HTTPException(status_code=503, detail="Meko is not configured; this memory is unavailable.")
        try:
            result = meko_client.memory_get_by_id(external_id)
        except MekoUnavailable as exc:
            raise HTTPException(status_code=503, detail="Meko memory detail is temporarily unavailable.") from exc
        item = result.get("memory", result) if isinstance(result, dict) else {}
        if not isinstance(item, dict):
            item = {}
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        parsed_text = parse_approved_memory_text(item.get("text") or item.get("content") or "")
        if not (
            metadata.get("source") == "MEMORA-AI"
            and metadata.get("memora_verified") is True
            and metadata.get("review_status") == "approved"
        ):
            raise HTTPException(status_code=404, detail="Approved Meko memory not found.")
        try:
            outbox = (
                db.query(MekoMemoryOutbox)
                .filter(MekoMemoryOutbox.meko_memory_id == external_id)
                .order_by(MekoMemoryOutbox.id.desc())
                .first()
            )
        except Exception:
            db.rollback()
            outbox = None
        local_memory_id = outbox.memory_id if outbox else metadata.get("local_memory_id")
        audits = (
            db.query(MemoryAudit)
            .filter(MemoryAudit.memory_id == local_memory_id)
            .order_by(MemoryAudit.id.desc())
            .all()
            if (local_memory_id and is_staff) else []
        )
        raw_title = item.get("title") or metadata.get("title") or parsed_text.get("title") or "Approved Meko memory"
        raw_problem = item.get("problem_pattern") or metadata.get("problem_pattern") or parsed_text.get("problem_pattern") or ""
        raw_solution = item.get("solution") or metadata.get("solution") or parsed_text.get("solution") or item.get("text") or ""
        is_ticket_sourced = bool(
            outbox is not None
            or metadata.get("source_ticket_id") is not None
            or metadata.get("from_ticket")
            or str(metadata.get("source_key") or "").startswith("memora-ticket-")
        )
        return {
            "id": memory_id,
            "title": (
                raw_title
                if is_staff
                else public_memory_title(
                    item.get("category") or metadata.get("category"),
                    external_id,
                    raw_title=raw_title,
                    from_ticket=is_ticket_sourced,
                )
            ),
            "problem_pattern": (
                raw_problem
                if is_staff
                else (
                    PUBLIC_TICKET_MEMORY_PROBLEM_NOTICE
                    if is_ticket_sourced
                    else (redact_sensitive_text(raw_problem) or "")
                )
            ),
            "category": item.get("category") or metadata.get("category"),
            "solution": (
                raw_solution
                if is_staff
                else (redact_sensitive_text(raw_solution) or "")
            ),
            "confidence": metadata.get("confidence", 100),
            "verified": True,
            "has_embedding": True,
            "source_ticket_id": (
                metadata.get("source_ticket_id") or (outbox.ticket_id if outbox else None)
            ) if is_staff else None,
            "source": "meko_shared_knowledge" if (
                item.get("shared") is True or item.get("promoted") is True
                or metadata.get("shared") is True or metadata.get("promoted") is True
                or metadata.get("visibility") == "shared"
            ) else "meko_memory",
            "history": [
                {"id": audit.id, "action": audit.action, "ticket_id": audit.ticket_id,
                 "previous_solution": audit.previous_solution, "new_solution": audit.new_solution,
                 "previous_confidence": audit.previous_confidence,
                 "new_confidence": audit.new_confidence,
                 "similarity_score": audit.similarity_score,
                 "actor_name": audit.actor_name, "notes": audit.notes,
                 "created_at": audit.created_at}
                for audit in audits
            ],
        }
    try:
        memory_id = int(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Collective memory not found") from exc
    memory = db.query(CollectiveMemory).filter(CollectiveMemory.id == memory_id).first()
    if not memory or (not is_staff and not memory.verified):
        raise HTTPException(status_code=404, detail="Collective memory not found")

    audits = (
        db.query(MemoryAudit)
        .filter(MemoryAudit.memory_id == memory_id)
        .order_by(MemoryAudit.id.desc())
        .all()
        if is_staff else []
    )

    source_ticket = None
    if is_staff and memory.source_ticket_id:
        t = db.query(Ticket).filter(Ticket.id == memory.source_ticket_id).first()
        if t:
            source_ticket = {"id": t.id, "title": t.title, "category": t.category}

    payload = _serialize_memory(memory, include_internal=is_staff)
    payload["source_ticket"] = source_ticket
    payload["history"] = [
        {
            "id": a.id,
            "action": a.action,
            "ticket_id": a.ticket_id,
            "previous_solution": a.previous_solution,
            "new_solution": a.new_solution,
            "previous_confidence": a.previous_confidence,
            "new_confidence": a.new_confidence,
            "similarity_score": a.similarity_score,
            "actor_name": a.actor_name,
            "notes": a.notes,
            "created_at": a.created_at,
        }
        for a in audits
    ]
    return payload


# --------------------------------------------------
# HUMAN-IN-THE-LOOP REVIEW & FEEDBACK
# --------------------------------------------------

@app.post("/api/tickets/{ticket_id}/feedback")
def submit_ticket_feedback(
    ticket_id: int,
    feedback: TicketFeedback,
    db: Session = Depends(get_db),
    reviewer: User = Depends(require_roles("Administrator", "Reviewer")),
):
    try:
        ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        action = feedback.action.strip().lower()
        if action not in {"accepted", "rejected"}:
            raise HTTPException(status_code=400, detail="Action must be accepted or rejected")

        if ticket.status == "resolved":
            raise HTTPException(status_code=400, detail="This ticket is already resolved")

        if action == 'accepted':
            lock_memory_creation(db)
        existing_approved = (
            db.query(Solution)
            .filter(
                Solution.ticket_id == ticket.id,
                Solution.review_status == "approved",
                Solution.verified.is_(True),
                Solution.generation_method.is_distinct_from("memory"),
            )
            .first()
        )
        if existing_approved and action == "accepted":
            raise HTTPException(
                status_code=400,
                detail="This ticket already has an approved solution.",
            )

        now = datetime.now(timezone.utc)

        if action == "accepted":
            solution_text = feedback.solution_text.strip() if feedback.solution_text else ""
            if not solution_text:
                raise HTTPException(
                    status_code=400,
                    detail="Please provide a human-reviewed solution.",
                )

            sensitive_solution = find_sensitive_categories(solution_text)
            if sensitive_solution:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Remove sensitive customer information or credentials "
                        f"({', '.join(sensitive_solution)}) from the solution before approving it."
                    ),
                )

            stored_solution, solution_details = get_latest_agent_solution(db, ticket_id)
            generation_method = (
                solution_details.get("generation_method") if solution_details else None
            )

            if (
                stored_solution
                and solution_text == stored_solution.strip()
                and generation_method in {"validation_failed", "fallback", "error_fallback"}
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Please provide a corrected human-reviewed solution before approval.",
                )

            new_solution = Solution(
                ticket_id=ticket.id,
                solution_text=solution_text,
                source=(
                    solution_details.get("source")
                    if solution_details and solution_text == (stored_solution or "").strip()
                    else "Human Investigation"
                ),
                generation_method="human_reviewed",
                verified=True,
                review_status="approved",
                reviewed_by=reviewer.id,
                reviewed_at=now,
            )
            db.add(new_solution)

            safe_memory_title = redact_sensitive_text(ticket.title) or ticket.title
            safe_memory_problem = redact_sensitive_text(ticket.description) or ticket.description

            problem_text = MemoryRetrievalAgent.normalize_text(
                f"{safe_memory_title}. {safe_memory_problem}"
            )
            problem_embedding = generate_embedding(problem_text)

            matched_memory = resolve_collective_memory(
                db, category=ticket.category, title=safe_memory_title, problem=safe_memory_problem,
                solution=solution_text, confirmed_ids=feedback.confirmed_distinct_memory_ids,
            )

            if matched_memory:
                memory_id = matched_memory.id
                memory_to_publish = matched_memory

                db.add(
                    MemoryAudit(
                        memory_id=memory_id,
                        ticket_id=ticket.id,
                        action="reused",
                        new_solution=solution_text,
                        new_confidence=matched_memory.confidence,
                        actor_id=reviewer.id,
                        actor_name=reviewer.username,
                        notes="Reused an identical verified memory with the same approved solution.",
                    )
                )
                result_message = (
                    "Existing verified memory reused for the approved solution."
                )
            else:
                new_memory = CollectiveMemory(
                    title=safe_memory_title,
                    problem_pattern=safe_memory_problem,
                    category=ticket.category,
                    solution=solution_text,
                    confidence=90,
                    verified=True,
                    embedding=problem_embedding,
                    source_ticket_id=ticket.id,
                    approved_by=reviewer.id,
                )
                db.add(new_memory)
                db.flush()
                memory_id = new_memory.id
                memory_to_publish = new_memory

                db.add(
                    MemoryAudit(
                        memory_id=memory_id,
                        ticket_id=ticket.id,
                        action="created",
                        new_solution=solution_text,
                        new_confidence=90,
                        actor_id=reviewer.id,
                        actor_name=reviewer.username,
                        notes=f"Created from approved ticket #{ticket.id}.",
                    )
                )
                result_message = (
                    "New verified memory created with human-approved solution."
                )

            ticket.status = "resolved"
            ticket.matched_memory_id = memory_id

            db.add(
                AgentActivity(
                    ticket_id=ticket.id,
                    agent_name=f"Human Reviewer ({reviewer.username})",
                    action="solution_accepted",
                    status="success",
                    details={
                        "reviewer_id": reviewer.id,
                        "reviewer_username": reviewer.username,
                        "solution": solution_text,
                        "memory_id": memory_id,
                        "duplicate_similarity": None,
                        "duplicate_match_kind": "exact_text" if matched_memory else None,
                        "duplicate_threshold": DUPLICATE_PROBLEM_THRESHOLD,
                        "result": result_message,
                    },
                )
            )

            # Queue Meko delivery in the same PostgreSQL transaction as the
            # approval, local memory update, audit and resolved ticket state.
            delivery = None
            if matched_memory:
                delivery = (db.query(MekoMemoryOutbox)
                            .filter(MekoMemoryOutbox.memory_id == memory_to_publish.id)
                            .order_by(MekoMemoryOutbox.id.desc()).first())
            if delivery is None:
                delivery = enqueue_approved_learning(
                    db, ticket_id=ticket.id, memory_id=memory_to_publish.id, actor_id=reviewer.id,
                    title=memory_to_publish.title, problem_pattern=memory_to_publish.problem_pattern,
                    solution=memory_to_publish.solution, category=memory_to_publish.category,
                )

            db.commit()
            db.refresh(ticket)

            log_security_event(
                db=db,
                action="solution_approved",
                event_status="success",
                resource=f"ticket:{ticket.id}",
                user=reviewer,
                details={"memory_id": memory_id},
            )

            return {
                "message": result_message,
                "ticket_id": ticket.id,
                "memory_id": memory_id,
                "status": ticket.status,
                "verified": True,
                "reviewed_by": reviewer.username,
                "duplicate_memory": matched_memory is not None,
                "duplicate_similarity": None,
                "duplicate_match_kind": "exact_text" if matched_memory else None,
                "saved_solution": solution_text,
                "meko_write_status": delivery.status,
            }

        # REJECT SOLUTION (never modifies CollectiveMemory)
        reason = (
            feedback.reason.strip()
            if feedback.reason and feedback.reason.strip()
            else "Human reviewer rejected the suggested solution."
        )
        ticket.status = "needs_human_review"

        rejected_sol = Solution(
            ticket_id=ticket.id,
            solution_text=(feedback.solution_text or "").strip()
            or "Rejected suggested solution.",
            source="Human Investigation",
            generation_method="rejected",
            verified=False,
            review_status="rejected",
            rejection_reason=reason,
            reviewed_by=reviewer.id,
            reviewed_at=now,
        )
        db.add(rejected_sol)

        db.add(
            AgentActivity(
                ticket_id=ticket.id,
                agent_name=f"Human Reviewer ({reviewer.username})",
                action="solution_rejected",
                status="warning",
                details={
                    "reviewer_id": reviewer.id,
                    "reviewer_username": reviewer.username,
                    "reason": reason,
                    "suggested_solution": feedback.solution_text,
                    "result": "Requires human investigation",
                },
            )
        )
        db.commit()

        log_security_event(
            db=db,
            action="solution_rejected",
            event_status="success",
            resource=f"ticket:{ticket.id}",
            user=reviewer,
            details={"reason": reason},
        )

        return {
            "message": "Solution rejected. Ticket sent for human investigation.",
            "ticket_id": ticket.id,
            "status": ticket.status,
            "verified": False,
            "reviewed_by": reviewer.username,
            "reason": reason,
        }

    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        logger.exception("Ticket feedback error: %s", error)
        raise HTTPException(status_code=500, detail="Could not process ticket feedback")


@app.get("/api/reviews/pending")
def get_pending_reviews(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _reviewer: User = Depends(require_roles("Administrator", "Reviewer", "Support Agent")),
):
    tickets = (
        db.query(Ticket)
        .filter(Ticket.status == "needs_human_review")
        .order_by(Ticket.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    pending = []
    for ticket in tickets:
        latest_sol = get_latest_solution_record(db, ticket.id)
        agent_sol_text, agent_sol_details = get_latest_agent_solution(db, ticket.id)
        item = _serialize_ticket(ticket, latest_sol)
        item["suggested_solution"] = (
            latest_sol.solution_text if latest_sol else agent_sol_text
        )
        item["solution_details"] = agent_sol_details
        pending.append(item)
    return pending


@app.get("/api/reviews/history")
def get_review_history(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles("Administrator", "Reviewer", "Support Agent")),
):
    rows = (
        db.query(Solution, Ticket, User)
        .join(Ticket, Solution.ticket_id == Ticket.id)
        .outerjoin(User, Solution.reviewed_by == User.id)
        .filter(Solution.review_status.in_(["approved", "rejected"]))
        .order_by(Solution.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [
        {
            "solution_id": sol.id,
            "ticket_id": ticket.id,
            "ticket_title": ticket.title,
            "ticket_category": ticket.category,
            "ticket_status": ticket.status,
            "review_status": sol.review_status,
            "verified": sol.verified,
            "solution_text": sol.solution_text,
            "rejection_reason": sol.rejection_reason,
            "reviewer_username": user.username if user else None,
            "reviewed_at": sol.reviewed_at or sol.created_at,
        }
        for sol, ticket, user in rows
    ]


# --------------------------------------------------
# DASHBOARD & GLOBAL ACTIVITIES
# --------------------------------------------------

@app.get("/api/dashboard/stats")
def get_dashboard_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ticket_query = db.query(Ticket)
    if current_user.role not in TICKET_STAFF_ROLES:
        ticket_query = ticket_query.filter(Ticket.created_by == current_user.id)

    category_dist: dict[str, int] = {}
    status_dist: dict[str, int] = {}
    priority_dist: dict[str, int] = {}
    total_tickets = open_tickets = resolved_tickets = pending_reviews = 0
    ticket_groups = ticket_query.with_entities(
        Ticket.category, Ticket.status, Ticket.priority, func.count(Ticket.id)
    ).group_by(Ticket.category, Ticket.status, Ticket.priority)
    for category, status, priority, count in ticket_groups:
        total_tickets += count
        open_tickets += count if status == "open" else 0
        resolved_tickets += count if status == "resolved" else 0
        pending_reviews += count if status == "needs_human_review" else 0
        cat, st, pr = category or "Uncategorized", status or "unknown", priority or "Medium"
        category_dist[cat] = category_dist.get(cat, 0) + count
        status_dist[st] = status_dist.get(st, 0) + count
        priority_dist[pr] = priority_dist.get(pr, 0) + count

    is_staff = _is_staff_user(current_user)
    verified_memories = (
        db.query(CollectiveMemory).filter(CollectiveMemory.verified.is_(True)).count()
    )
    total_memories = db.query(CollectiveMemory).count() if is_staff else verified_memories
    with_embeddings = (
        db.query(CollectiveMemory).filter(
            CollectiveMemory.verified.is_(True) if not is_staff else True,
            CollectiveMemory.embedding.isnot(None),
        ).count()
    )
    total_reuses = (
        db.query(func.coalesce(func.sum(CollectiveMemory.usage_count), 0))
        .filter(CollectiveMemory.verified.is_(True) if not is_staff else True)
        .scalar()
        or 0
    )

    # Stream only the JSON details needed for portable aggregation.
    retrieval_query = db.query(AgentActivity.details).filter(
        AgentActivity.agent_name == "Memory Retrieval Agent"
    )
    if not is_staff:
        retrieval_query = retrieval_query.filter(
            AgentActivity.ticket_id.in_(
                db.query(Ticket.id).filter(Ticket.created_by == current_user.id).statement
            )
        )
    retrieval_activities = retrieval_query.yield_per(200)
    retrieval_hits = retrieval_total = 0
    retrieval_sources = {
        "meko_hits": 0,
        "postgres_fallback_hits": 0,
        "meko_searches": 0,
        "knowledge_base_hits": 0,
        "first_time_tickets": 0,
        "repeat_tickets": 0,
    }
    for (details,) in retrieval_activities:
        details = details if isinstance(details, dict) else {}
        retrieval_total += 1
        retrieval_hits += int(details.get("memory_found") is True)
        source = details.get("memory_source")
        meko_status = details.get("meko_status")
        knowledge_base_hits = details.get("knowledge_base_hits")
        retrieval_sources["meko_hits"] += int(source in {"meko_memory", "meko_shared_knowledge"})
        retrieval_sources["postgres_fallback_hits"] += int(source == "postgres_fallback")
        if is_staff:
            retrieval_sources["meko_searches"] += int(meko_status in {"available", "unavailable"})
            retrieval_sources["knowledge_base_hits"] += int(knowledge_base_hits or 0)
        repeated = source in {"meko_memory", "meko_shared_knowledge", "postgres_fallback"}
        retrieval_sources["repeat_tickets"] += int(repeated)
        retrieval_sources["first_time_tickets"] += int(not repeated)
    retrieval_hit_rate = round(retrieval_hits / retrieval_total * 100, 1) if retrieval_total else 0.0

    recent_tickets_rows = (
        ticket_query.order_by(Ticket.id.desc()).limit(5).all()
    )
    activity_query = db.query(AgentActivity)
    if not is_staff:
        activity_query = activity_query.filter(AgentActivity.ticket_id.in_(
            db.query(Ticket.id).filter(Ticket.created_by == current_user.id).statement
        ))

    recent_activities = activity_query.order_by(AgentActivity.id.desc()).limit(8).all()

    return {
        "tickets": {
            "total": total_tickets,
            "open": open_tickets,
            "resolved": resolved_tickets,
            "needs_human_review": pending_reviews,
        },
        "memories": {
            "total": total_memories,
            "verified": verified_memories,
            "unverified": (total_memories - verified_memories) if is_staff else 0,
            "with_embeddings": with_embeddings,
            "total_reuses": int(total_reuses),
        },
        "retrieval": {
            "total_searches": retrieval_total,
            "hits": retrieval_hits,
            "hit_rate_percent": retrieval_hit_rate,
            **retrieval_sources,
        },
        "distributions": {
            "categories": category_dist,
            "statuses": status_dist,
            "priorities": priority_dist,
        },
        "recent_tickets": [_serialize_ticket(t, include_internal=is_staff) for t in recent_tickets_rows],
        "recent_activities": [_serialize_activity(a, include_internal=is_staff) for a in recent_activities],
    }


@app.get("/api/activities")
def get_all_activities(
    agent_name: str | None = None,
    activity_status: str | None = Query(default=None, alias="status"),
    ticket_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_staff = _is_staff_user(current_user)
    query = db.query(AgentActivity)
    if not is_staff:
        user_ticket_ids = [
            row[0]
            for row in db.query(Ticket.id).filter(Ticket.created_by == current_user.id).all()
        ]
        if not user_ticket_ids:
            return []
        query = query.filter(AgentActivity.ticket_id.in_(user_ticket_ids))

    if agent_name and agent_name != "all":
        query = query.filter(AgentActivity.agent_name == agent_name)
    if activity_status and activity_status != "all":
        query = query.filter(AgentActivity.status == activity_status)
    if ticket_id is not None:
        query = query.filter(AgentActivity.ticket_id == ticket_id)

    rows = query.order_by(AgentActivity.id.desc()).offset(offset).limit(limit).all()
    return [_serialize_activity(row, include_internal=is_staff) for row in rows]
