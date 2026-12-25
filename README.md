# MEMORA AI — Collective Intelligence for AI Support

An AI-powered collective intelligence platform for intelligent IT support using multi-agent AI, FastEmbed ONNX semantic retrieval, PostgreSQL full-text lexical fallback, Meko Cloud integration, and human-reviewed memory reuse.

**Team:** Thangaraj E, Thanusri A  
**Repository:** https://github.com/25cs276-glitch/MEMORA-AI

MEMORA AI is a human-reviewed IT support platform that turns resolved support tickets into searchable, reusable organizational knowledge. Four cooperating agents classify incoming tickets, retrieve verified memories, generate validated troubleshooting steps when needed, and enforce human review before any new or conflicting solution enters collective memory.

Meko Cloud is supported as the primary remote AI memory provider when configured (`MEKO_ENABLED=true` with `MEKO_API_KEY`). PostgreSQL (local PostgreSQL or Neon) is the operational system of record and preserves `collective_memories` with both FastEmbed semantic vector search and cloud-safe lexical/full-text fallback.

## Architecture

```text
React + Vite Frontend (7 Pages, Vercel)
        │ JWT-authenticated HTTPS REST API
        ▼
FastAPI + SQLAlchemy (Render / Local Uvicorn) ── MEMORAOrchestrator
        │                                             ├─ 1. Ticket Analysis Agent (Rules + optional Cloud/Ollama JSON)
        │                                             ├─ 2. Memory Retrieval Agent (Meko -> FastEmbed -> PG Lexical)
        │                                             ├─ 3. Solution Agent (Verified Memory -> OpenRouter Free -> Ollama -> Human)
        │                                             └─ 4. Verification Agent (Strict Provenance & Threshold Gate)
        ├─ OpenRouter Free Models (cloud): google/gemma-4-26b-a4b-it:free + openrouter/free (MEMORA_ALLOW_PAID_AI=false)
        ├─ Meko Cloud MCP (optional): context_search, memory_search, knowledgebase_search, outbox delivery
        ├─ PostgreSQL / Neon: users, tickets, solutions, collective_memories, memory_audits,
        │                     agent_activities, security_audit_logs, meko_memory_outbox
        ├─ FastEmbed (ONNX): sentence-transformers/all-MiniLM-L6-v2 (384-d, cached in backend/.model_cache)
        └─ Ollama (optional local dev): qwen2.5:3b with bounded concurrency & queue
```

## Features

- **Multi-Agent Ticket Pipeline:** Deterministic rule + optional Ollama-assisted classification, priority assignment, entity/symptom extraction, retrieval, generation, and verification.
- **Three-Tier Verified Memory Retrieval:**
  1. **Meko Cloud MCP** (when configured and reachable) for explicitly MEMORA-approved memories.
  2. **FastEmbed ONNX Embeddings** (`sentence-transformers/all-MiniLM-L6-v2`, 384-d cosine similarity, threshold `0.75`, verification gate `0.78`) without PyTorch.
  3. **Database-Backed Lexical & Exact-Match Fallback** (PostgreSQL `tsvector` + `ts_rank_cd` when embeddings are disabled or unavailable): reuses exact repeated verified tickets, preserves technical numbers/error codes/commands/flags/negations, blocks silent reuse on conflicting exact solutions, and never labels lexical rank as cosine similarity.
- **Zero-Cost Cloud AI Generation (OpenRouter Free Tier):** Configured via `MEMORA_AI_PROVIDER=openrouter`, `MEMORA_CLOUD_AI_ENABLED=true`, `MEMORA_ALLOW_PAID_AI=false`, and `OPENROUTER_MODEL=google/gemma-4-26b-a4b-it:free` (with optional `$0` `openrouter/free` fallback) so production runs on Render independently of any developer laptop. Prompts strip customer PII/credentials (`backend/privacy.py`) before transmission, never fall back to paid models, and route gracefully to `Human Investigation` on free-tier quota/rate limits.
- **Resilient Local Ollama Integration (`qwen2.5:3b`):** Optional local development/self-hosted inference with bounded concurrency, queue limits, JSON schema validation, and safety checks.
- **Human Review & Duplicate/Conflict Safeguards:** Editable approval or mandatory-reason rejection; advisory-locked duplicate detection (`backend/duplicate_memory.py`) requiring explicit confirmation (`409` -> `confirmed_distinct_memory_ids`) when similar or conflicting solutions exist.
- **Security & Customer Privacy Isolation:** Bcrypt password hashing, HS256 JWT authentication, 4 RBAC roles (`Administrator`, `Reviewer`, `Support Agent`, `Regular User`), strict per-customer ticket/activity isolation, redaction of internal rejection reasons/error diagnostics/unverified memories from `Regular User`, `backend/privacy.py` PII/credential redaction before storing or transmitting approved learnings to Meko, accidental-PII publication blocking on human review approval, masking originating ticket titles/descriptions in customer-facing shared memories, security response headers, and sliding-window rate limiting.
- **Transactional Outbox & Auditability:** `MemoryAudit`, `SecurityAuditLog`, `AgentActivity`, and idempotency-keyed `MekoMemoryOutbox` with crash recovery and reconciliation.

## Technology Stack

- **Frontend:** React 19, Vite 8, JavaScript, CSS.
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Pydantic 2, PyJWT, bcrypt.
- **Database:** PostgreSQL 15+ (tested locally on PostgreSQL 18.7) / Neon; isolated SQLite for unit/integration tests.
- **Embeddings:** FastEmbed (`fastembed>=0.7.0`, ONNX Runtime) running `sentence-transformers/all-MiniLM-L6-v2` (384 dimensions).
- **LLM Inference:** Ollama (`qwen2.5:3b`).

## Local Setup & Exact Run Commands

### Prerequisites

- Python 3.12
- Node.js 20+ and npm
- PostgreSQL (local or Neon)
- Optional for local AI generation: Ollama (`ollama pull qwen2.5:3b`)

### 1. Backend Setup

```powershell
cd backend
Copy-Item .env.example .env
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Generate a persistent JWT secret (32+ bytes) and set database/env values in `backend/.env`:

```powershell
.\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

Pre-download the FastEmbed ONNX model into `backend/.model_cache` (recommended so serving never waits on Hugging Face downloads):

```powershell
.\venv\Scripts\python.exe download_model.py
```

### 2. Database Schema & Migrations

Normal FastAPI startup does **not** run schema migrations. Apply Alembic migrations explicitly against your target database (example using `memora_ai_test`):

```powershell
$env:MEMORA_MIGRATION_DATABASE_URL = "postgresql+psycopg://<user>:<password>@localhost:5432/memora_ai_test"
$env:MEMORA_MIGRATION_TARGET = "memora_ai_test"
.\scripts\migrate_db.ps1 -Action upgrade -ConfirmTargetDatabase memora_ai_test
```

For disposable local development databases without Alembic history, `scripts/init_local_db.ps1` runs the additive initializer after explicit target confirmation.

### 3. Start Ollama (Optional for Local Generation)

```powershell
ollama pull qwen2.5:3b
ollama serve
```

If exposing local Ollama to a remote Render backend through a private HTTPS tunnel (never expose raw port `11434` publicly):

```powershell
$env:OLLAMA_AUTH_TOKEN = "<32+_char_random_token>"
.\backend\venv\Scripts\python.exe .\scripts\ollama_proxy.py
```

### 4. Start Backend API

```powershell
cd backend
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

Or use the helper script from repo root:

```powershell
.\scripts\start_backend.ps1
```

- Health check: `http://127.0.0.1:8000/health`
- Status check: `http://127.0.0.1:8000/api/status`
- Swagger UI (development only): `http://127.0.0.1:8000/docs`

### 5. Start Frontend

In a second terminal:

```powershell
cd frontend
Copy-Item .env.example .env
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173`. When the `users` table is empty, the UI presents initial Administrator setup.

## Deployment (Render + Vercel + Neon)

- **Backend (Render):**
  - Root directory: `backend`
  - Install command: `pip install -r requirements-render.txt && python download_model.py` (or set `MEMORA_EMBEDDINGS_ENABLED=false` to run in ultra-lightweight lexical cloud mode without ONNX model caching)
  - Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1`
  - Required env vars: `MEMORA_ENV=production`, `MEMORA_JWT_SECRET` (32+ random bytes), `DATABASE_URL` (Neon Postgres URL), `CORS_ORIGINS=https://<your-vercel-domain>`, `MEMORA_EMBEDDINGS_ENABLED` (`true` if FastEmbed cached, else `false`), `MEMORA_AI_PROVIDER=openrouter`, `MEMORA_CLOUD_AI_ENABLED=true`, `MEMORA_ALLOW_PAID_AI=false`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL=google/gemma-4-26b-a4b-it:free`, `MEMORA_OLLAMA_ENABLED=false`.
- **Frontend (Vercel):**
  - Root directory: `frontend`
  - Build command: `npm run build`
  - Output directory: `dist`
  - Environment variable: `VITE_API_BASE_URL=https://<your-render-backend-domain>`

## Tests & Quality Checks

Backend unit, security, Ollama, FastEmbed, and E2E tests (run from repository root):

```powershell
.\backend\venv\Scripts\python.exe -m pytest backend/tests -v
```

Opt-in native PostgreSQL full-text search and concurrency tests (requires an empty loopback DB matching `memora_text_search_test`):

```powershell
$env:MEMORA_ISOLATED_PG_TEST = "1"
$env:MEMORA_TEST_POSTGRES_URL = "postgresql+psycopg://<user>:<password>@127.0.0.1:5432/memora_text_search_test"
.\backend\venv\Scripts\python.exe -m pytest backend/tests/test_text_memory_postgres.py -v
```

Frontend tests, lint, and production build:

```powershell
npm --prefix frontend test
npm --prefix frontend run lint
npm --prefix frontend run build
```

Offline dataset validation (`dataset/it_helpdesk_eval.json` — 36 synthetic tickets, 10 synthetic memories):

```powershell
.\backend\venv\Scripts\python.exe .\experiments\benchmark_meko.py --validate-only
```

## Security & Known Limitations

- **Never commit `.env` files, API keys, database URLs, or model caches.**
- **Production guards:** `MEMORA_ENV=production` disables `/docs`, `/redoc`, and `/openapi.json`, rejects weak/placeholder `MEMORA_JWT_SECRET` (< 32 bytes), and rejects missing or wildcard `CORS_ORIGINS`.
- **Single-worker rate limiting:** `SlidingWindowRateLimiter` is in-memory per process; run `--workers 1` or move rate limiting to Redis before scaling to multiple API workers.
- **In-process cosine scan:** Embedding search scans verified rows in Python (`O(N)`); add `pgvector` HNSW indexing for very large memory collections.
- **Private Ollama tunnel:** Cloud deployments must either disable Ollama (`MEMORA_OLLAMA_ENABLED=false`) or connect over HTTPS with `OLLAMA_AUTH_TOKEN` to a private tunnel/proxy; never expose raw Ollama to the public internet.

## Additional Documentation

- [Technical & Hackathon Documentation](docs/PROJECT_DOCUMENTATION.md)
- [Hackathon Submission Checklist & Demo Guide](docs/SUBMISSION_CHECKLIST.md)
- [Ollama Private Funnel Setup](docs/OLLAMA_TUNNEL.md)
- [Production Release Readiness](docs/RELEASE_READINESS.md)
- [Meko Integration Notes](docs/MEKO_INTEGRATION.md)
- [Demonstration Scenario](docs/DEMO_SCENARIO.md)
- [Test Report](TEST_REPORT.md)
- [Bounded Live Benchmark](BENCHMARK_REPORT.md)
