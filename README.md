# MEMORA AI — Collective Intelligence for AI Support

An AI-powered collective intelligence platform for intelligent IT support using multi-agent AI and verified memory reuse.


MEMORA AI is a human reviewed support platform that turns resolved support tickets into searchable, reusable organizational knowledge. Four cooperating agents classify incoming tickets, retrieve verified memories, generate a solution when needed, and decide whether a human review is required. Approved solutions become audited collective memories.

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
        ├─ PostgreSQL: users, tickets, solutions, memories, reviews, audit and activity records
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

Install the model once:

```powershell
ollama pull qwen2.5:3b
ollama list
```

## Local setup

### 1. Configure PostgreSQL and the backend

Create a development database using a local PostgreSQL administrator. Replace `memora_ai` below with the database you intend to use; never point setup or migration commands at a database containing data you need to preserve.

```powershell
psql -U postgres -c "CREATE DATABASE memora_ai;"
cd backend
Copy-Item .env.example .env
```

Edit `backend/.env` with the database connection values and a persistent local JWT secret. Generate one without putting it in shell history or source control:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Paste that value into the ignored `backend/.env` as `MEMORA_JWT_SECRET`. Set `DB_NAME` to the database you created. Create a virtual environment and install dependencies:

```powershell
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Initialize a new local development database only after confirming its name and that it is safe to initialize:

```powershell
.\venv\Scripts\python.exe init_db.py --confirm-target memora_ai
```

Normal FastAPI startup does not apply migrations. For versioned schema changes, configure `MEMORA_MIGRATION_DATABASE_URL` and `MEMORA_MIGRATION_TARGET` through a protected environment and run the explicit migration script only after reviewing its target:

```powershell
cd ..
.\scripts\migrate_db.ps1 -Action upgrade -ConfirmTargetDatabase memora_ai
```

### 2. Start FastAPI

From the repository root:

```powershell
.\scripts\start_backend.ps1
```

Or from `backend/` after activating its virtual environment:

```powershell
.\venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8000 --reload
```

The API health endpoint is `http://127.0.0.1:8000/health`; OpenAPI documentation is available at `http://127.0.0.1:8000/docs` in development.

### 3. Start React + Vite

In another PowerShell window:

```powershell
cd frontend
Copy-Item .env.example .env
npm install
npm run dev -- --host 127.0.0.1
```

Open `http://127.0.0.1:5173`. The frontend API base URL is set in `frontend/.env`.

When the `users` table is empty, the app presents initial setup to create the first Administrator. Administrators can create Reviewer, Support Agent, and Regular User accounts in Settings & Admin.

## Ticket lifecycle

1. Ticket Analysis classifies the issue and estimates priority.
2. Memory Retrieval searches verified collective memories using sentence embeddings.
3. Solution reuses a matching memory, or asks Ollama for a validated solution when no suitable memory exists.
4. Verification routes generated or otherwise unverified recommendations to human review.
5. A Reviewer or Administrator approves an edited solution or rejects it with a reason.
6. Approval resolves the ticket and creates or updates a verified memory with an audit record. Rejection leaves the ticket in review and does not add a memory.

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

The benchmark dataset and evaluation script are under `dataset/` and `experiments/`. See `docs/RELEASE_READINESS.md` for previously measured results and their limitations; benchmark figures are dataset-specific and are not a service-level guarantee.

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
