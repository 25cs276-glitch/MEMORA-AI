# MEMORA AI — Collective Intelligence for AI Support

An AI-powered collective intelligence platform for intelligent IT support using multi-agent AI and verified memory reuse.


MEMORA AI is a human reviewed support platform that turns resolved support tickets into searchable, reusable organizational knowledge. Four cooperating agents classify incoming tickets, retrieve verified memories, generate a solution when needed, and decide whether a human review is required. Approved solutions become audited collective memories.

Meko Cloud is the primary AI memory provider. PostgreSQL remains the operational database and preserves existing collective memories as fallback during transition.

## Architecture

```text
React + Vite browser app
        │ JWT authenticated REST API
        ▼
FastAPI + SQLAlchemy ── MEMORA orchestrator
        │                     ├─ Ticket Analysis Agent
        │                     ├─ Memory Retrieval Agent
        │                     ├─ Solution Agent
        │                     └─ Verification Agent
        ├─ Meko Cloud MCP: primary context search, approved learning and shared knowledge
        ├─ PostgreSQL: users, tickets, solutions, legacy-memory fallback, reviews, audits, activities and Meko outbox
        ├─ Sentence Transformers: all-MiniLM-L6-v2 embeddings
        └─ Ollama: qwen2.5:3b local solution generation
```

## Features

- Ticket submission with category and priority analysis.
- Semantic search over verified collective memories.
- Local Ollama generation when no suitable memory is found.
- Human review queue with editable approval or rejection and reason.
- Approved solutions create or update verified memories with audit history.
- Ticket details, dashboard statistics, and per-agent activity timeline.
- JWT authentication and role-based access for Administrators, Reviewers, Support Agents, and Regular Users.
- PostgreSQL-backed persistence and versioned Alembic migrations.
- Meko-first context search and knowledge-base search, with explicitly labeled PostgreSQL fallback.
- Human approvals are committed locally with an idempotency-keyed Meko outbox and retried after Meko failures.
- Meko status and retrieval-source metrics are exposed in the dashboard and activity history.

## Technology

- Frontend: React 19, Vite, JavaScript, CSS.
- Backend: Python, FastAPI, SQLAlchemy, Pydantic.
- Database: PostgreSQL.
- Embeddings: Sentence Transformers `all-MiniLM-L6-v2`.
- Local LLM: Ollama `qwen2.5:3b`.

## Requirements

- Windows PowerShell examples below; Python 3.12 is the documented backend version.
- Node.js and npm compatible with the Vite version in `frontend/package.json`.
- PostgreSQL available locally or at a configured host.
- Ollama installed with `qwen2.5:3b` pulled for generated solutions.
- A Meko Cloud API key and access to the existing `MEMORA-AI` datapack to enable hosted memory.

Install the model once:

```powershell
ollama pull qwen2.5:3b
ollama list
```

## Local setup

### 1. Configure PostgreSQL and the backend

Use only the existing dedicated `memora_ai_test` database for this integration workflow. It already has the application schema and outbox migration; do not recreate or reinitialize it. Before any database-changing command, verify `SELECT current_database()` returns exactly `memora_ai_test`; never target `memora_ai`. If the test database is unavailable, stop and arrange its setup separately.

```powershell
cd backend
Copy-Item .env.example .env
```

Edit `backend/.env` with the test database connection values (`DB_NAME=memora_ai_test`) and a persistent local JWT secret. Generate one without putting it in shell history or source control:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Paste that value into the ignored `backend/.env` as `MEMORA_JWT_SECRET`. Set `DB_NAME` to the database you created. Create a virtual environment and install dependencies:

```powershell
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Normal FastAPI startup does not apply migrations. Revision `a31df47e9c20` is already applied to `memora_ai_test`. For a deliberate recheck or future test-only upgrade, use the guarded helper, which verifies `current_database()` before Alembic runs:

```powershell
cd ..
.\scripts\apply_outbox_memora_ai_test.ps1 -Action current
```

For Meko Cloud, add these variables to the ignored `backend/.env`; leave the API key in a protected local file or secret store and never paste it into source control:

```dotenv
MEKO_ENABLED=true
MEKO_API_KEY=<set privately>
MEKO_MCP_URL=https://mcp.mekodata.ai/mcp
MEKO_DATAPACK_ID=75508a37-b7c0-49c9-9b4a-64a802e1d3a3
MEKO_TIMEOUT=8
MEKO_PROMOTE_APPROVED_MEMORIES=false
MEKO_SEARCH_KNOWLEDGE_BASE=true
```

Only enable `MEKO_PROMOTE_APPROVED_MEMORIES` after confirming the API key has owner/maintainer permission and the intended datapack sharing policy. Meko promotion moves approved memories out of private storage into shared knowledge. Normal FastAPI startup never applies migrations. Revision `a31df47e9c20` has been applied and verified only on `memora_ai_test`; no migration was run against `memora_ai`. See [Meko integration and database migration notes](docs/MEKO_INTEGRATION.md) before any migration.

### 2. Start FastAPI

From `backend/`, pin the application to the dedicated test database, verify its identity, and keep Meko promotion disabled:

```powershell
$env:DB_NAME = "memora_ai_test"
$env:DB_HOST = "localhost"
if (Select-String -Path .env -Pattern '^\s*DATABASE_URL\s*=' -Quiet) { throw "DATABASE_URL in .env bypasses the selected test database." }
$env:DATABASE_URL = $null
$env:MEKO_PROMOTE_APPROVED_MEMORIES = "false"
.\venv\Scripts\python.exe -c "from dotenv import load_dotenv; load_dotenv(); import os; os.environ['DB_NAME']='memora_ai_test'; os.environ['DB_HOST']='localhost'; os.environ.pop('DATABASE_URL',None); from database import engine; from sqlalchemy import text; c=engine.connect(); name=c.execute(text('SELECT current_database()')).scalar(); c.close(); print(name); raise SystemExit(0 if name=='memora_ai_test' else 1)"
if ($LASTEXITCODE -ne 0) { throw "Refusing to start: database identity is not memora_ai_test." }
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

The API health endpoint is `http://127.0.0.1:8000/health`; OpenAPI documentation is available at `http://127.0.0.1:8000/docs` in development.

### 3. Start React + Vite

In another PowerShell window:

```powershell
cd frontend
Copy-Item .env.example .env
npm install
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm run dev -- --host 127.0.0.1
```

Open `http://127.0.0.1:5173`. The frontend API base URL is set in `frontend/.env`.

When the `users` table is empty, the app presents initial setup to create the first Administrator. Administrators can create Reviewer, Support Agent, and Regular User accounts in Settings & Admin.

## Ticket lifecycle

1. Ticket Analysis classifies the issue and estimates priority.
2. Memory Retrieval searches Meko context first, then the Meko Knowledge Base; preserved verified PostgreSQL memories are fallback-only.
3. Solution reuses an explicitly MEMORA-approved Meko memory or verified PostgreSQL fallback, or asks Ollama when no suitable memory exists.
4. Verification routes generated or otherwise unverified recommendations to human review.
5. A Reviewer or Administrator approves an edited solution or rejects it with a reason.
6. Approval resolves the ticket and creates or updates the preserved PostgreSQL legacy record, audit event and transactional Meko outbox row. Rejection leaves the ticket in review and does not add a memory.

## Tests and quality checks

Backend tests use pytest:

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest tests -v
```

The PostgreSQL concurrency test is opt-in and accepts only `memora_ai_test`; set `MEMORA_TEST_DATABASE_URL` only when that disposable database is available and empty as required by the test.

Frontend checks:

```powershell
cd frontend
npm run lint
npm run build
```

The dataset under `dataset/` contains 36 synthetic tickets and 10 synthetic reference memories. Validate without database or network access:

```powershell
..\backend\venv\Scripts\python.exe .\experiments\benchmark_meko.py --validate-only
```

The live Ticket A approval -> Meko outbox -> Ticket B reuse flow was verified on 2026-12-19 using a synthetic Software Issue and the existing `MEMORA-AI` datapack. Ticket B explicitly reported `Meko Memory` (not PostgreSQL fallback); the controlled report is in [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md). No benchmark memories were seeded and promotion remained disabled. The full 36-ticket live benchmark was not run. `experiments/evaluation_report.json` is the historical PostgreSQL-only baseline, not Meko performance.

Current targeted tests and browser evidence are in [TEST_REPORT.md](TEST_REPORT.md); operational and production gates are in [RELEASE_READINESS.md](docs/RELEASE_READINESS.md).

## Database backup and restore

PowerShell backup and restore helpers are in `scripts/`. They require explicit database targets and confirmations. Use a separate disposable database for restore validation. Inspect the script and confirm the target before running; never restore over a database with records you need.

## Security notes

- Never commit `.env` files, passwords, JWT secrets, private keys, dumps, or local model files.
- Use a unique persistent `MEMORA_JWT_SECRET` of at least 32 bytes in production and set `MEMORA_ENV=production`.
- Set `CORS_ORIGINS` to the exact trusted frontend origins.
- Use HTTPS, a protected secret manager, backups, and a shared rate limiter for multi-worker production deployments.
- Protect PostgreSQL and Ollama from untrusted network access. Ollama is configured as a local dependency by default.

## Documentation

- [Project technical documentation](docs/PROJECT_DOCUMENTATION.md)
- [Release readiness and known limitations](docs/RELEASE_READINESS.md)
- [Demonstration scenario](docs/DEMO_SCENARIO.md)

## Final handoff

- [Demonstration checklist](docs/MEKO_DEMO.md)
- [Architecture and agent workflow](docs/PROJECT_DOCUMENTATION.md)
- [Recorded live benchmark and limitations](BENCHMARK_REPORT.md)
- [Release readiness and recovery checklist](docs/RELEASE_READINESS.md)
- [Previous test evidence](TEST_REPORT.md)

The local demo uses the existing test schema. Startup does not run migrations. A single live ticket pair demonstrated Meko reuse; broader latency and retrieval accuracy remain unverified. Production requires independent review and approval of the deployment environment and database plan.

### Challenge 2
Team members are Thangaraj E and Thanusri A. See the [technical report](docs/PROJECT_DOCUMENTATION.md), [demo checklist](docs/MEKO_DEMO.md) and [bounded benchmark](BENCHMARK_REPORT.md). The live evidence covers one private Meko memory reuse pair. Shared datapack visibility and a full live corpus benchmark remain unverified.
