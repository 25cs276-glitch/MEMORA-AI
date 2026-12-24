from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import logging
import os
import secrets
import threading
import time

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy.orm import Session

from database import SessionLocal
from models import SecurityAuditLog, User

logger = logging.getLogger("memora.security")

ROLES = ("Administrator", "Reviewer", "Support Agent", "Regular User")
REVIEW_ALLOWED_ROLES = {"Administrator", "Reviewer"}
TICKET_STAFF_ROLES = {"Administrator", "Reviewer", "Support Agent"}

_RUNTIME_ENV = os.getenv("MEMORA_ENV", "development").strip().lower()
_ENV_JWT_SECRET = os.getenv("MEMORA_JWT_SECRET", "").strip()
_INSECURE_SECRET_VALUES = {
    "replace_with_a_long_random_secret_string", "change_me", "changeme",
    "secret", "development", "test",
}

if _RUNTIME_ENV == "production":
    secret_lower = _ENV_JWT_SECRET.lower()
    if (
        len(_ENV_JWT_SECRET.encode("utf-8")) < 32
        or secret_lower in _INSECURE_SECRET_VALUES
        or any(marker in secret_lower for marker in ("replace", "placeholder", "generate", "your_secret"))
    ):
        raise RuntimeError(
            "Production requires MEMORA_JWT_SECRET with at least 32 bytes of non-placeholder material."
        )
    JWT_SECRET = _ENV_JWT_SECRET
elif _ENV_JWT_SECRET:
    JWT_SECRET = _ENV_JWT_SECRET
else:
    JWT_SECRET = secrets.token_urlsafe(32)
    logger.warning(
        "MEMORA_JWT_SECRET is not set; using an ephemeral development secret. "
        "Set it in backend/.env to keep sessions across restarts."
    )
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("MEMORA_JWT_EXPIRE_MINUTES", "480"))

bearer_scheme = HTTPBearer(auto_error=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except (ValueError, TypeError):
        return False


def create_access_token(user: User) -> str:
    """Create a signed JWT access token for an authenticated user."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=JWT_EXPIRE_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Decode and validate a JWT access token."""
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc


def log_security_event(
    db: Session,
    action: str,
    event_status: str,
    resource: str | None = None,
    user: User | None = None,
    username: str | None = None,
    details: dict | None = None,
) -> None:
    """Persist a security audit event safely without disrupting main flow."""
    try:
        entry = SecurityAuditLog(
            user_id=user.id if user else None,
            username=user.username if user else username,
            action=action,
            resource=resource,
            status=event_status,
            details=details or {},
        )
        db.add(entry)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Failed to persist security audit log: %s", exc)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Require a valid JWT bearer token and active user account."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("sub")
    try:
        uid = int(user_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication subject.",
        ) from exc

    user = db.query(User).filter(User.id == uid).first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or not found.",
        )
    return user


def require_roles(*allowed_roles: str):
    """FastAPI dependency enforcing role-based access control."""

    def _dependency(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if current_user.role not in allowed_roles:
            log_security_event(
                db=db,
                action="rbac_access_denied",
                event_status="denied",
                resource=f"roles:{','.join(allowed_roles)}",
                user=current_user,
                details={"user_role": current_user.role},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this action.",
            )
        return current_user

    return _dependency


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter per client key."""

    def __init__(self, max_keys: int = 10_000):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def check(self, key: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if key not in self._hits and len(self._hits) >= self._max_keys:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    del self._hits[k]
                if len(self._hits) >= self._max_keys:
                    oldest_key = next(iter(self._hits))
                    del self._hits[oldest_key]
            bucket = self._hits[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Please wait before retrying.",
                )
            bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limiter = SlidingWindowRateLimiter()


def _client_identity(request: Request) -> str:
    if os.getenv("MEMORA_TRUST_PROXY_HEADERS", "false").strip().lower() in {"1", "true", "yes", "on"}:
        forwarded = request.headers.get("x-forwarded-for", "").strip()
        if forwarded:
            # Use the right-most proxy-appended hop when running behind a trusted reverse proxy.
            return forwarded.split(",")[-1].strip() or "unknown"
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(scope: str, max_requests: int, window_seconds: int = 60):
    """Dependency factory to rate limit requests by client host and scope."""

    def _limiter(request: Request) -> None:
        client_host = _client_identity(request)
        rate_limiter.check(f"{scope}:{client_host}", max_requests, window_seconds)

    return _limiter
