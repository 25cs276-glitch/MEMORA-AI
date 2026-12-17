# MEMORA AI — Production Release Readiness

Status: **not deployed; production release requires the checklist below.** This document records verified repository behavior and benchmark evidence. It is not a deployment approval.

## Production deployment checklist

### Runtime and environment

- [ ] Use Python 3.12 and install `backend/requirements.txt` in an isolated virtual environment.
- [ ] Use PostgreSQL 15 or later with a dedicated database and least-privilege application role. The application uses SQLAlchemy with `psycopg`; local integration tests use isolated SQLite instead.
- [ ] Configure `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, and `DB_NAME`, or configure `DATABASE_URL` (it takes precedence in `backend/database.py`). Never place credentials in source control or logs.
- [ ] Set `MEMORA_ENV=production`.
- [ ] Set `MEMORA_JWT_SECRET` to persistent randomly generated material of at least 32 bytes. Production import fails if it is missing, short, or contains recognized placeholder text. Secret rotation invalidates existing sessions. **The inspected `backend/.env` did not define `MEMORA_ENV` or `MEMORA_JWT_SECRET`; production startup is not ready until these are configured.** No secret values were inspected or included here.
- [ ] Set `MEMORA_JWT_EXPIRE_MINUTES` to the approved session lifetime.
- [ ] Set `CORS_ORIGINS` to the exact deployed frontend origins. Production rejects missing or wildcard origins. Use HTTPS at the ingress/reverse proxy; CORS is not a substitute for transport security.
- [ ] Review `LOG_LEVEL`; prevent secrets, credentials, and sensitive ticket content from being exposed in logs.
- [ ] Ensure the frontend build receives `VITE_API_BASE_URL` pointing at the deployed API. Vite embeds this value at build time. Keep the API origin aligned with backend CORS configuration.

### PostgreSQL, schema, and recovery

- [ ] Confirm PostgreSQL connectivity and take a verified custom-format `pg_dump` backup before a schema operation or release.
- [ ] Normal FastAPI startup and `scripts/start_backend.ps1` do not run schema changes. The legacy `init_db.py` initializer remains an explicit local-development command and requires `--confirm-target`.
- [ ] Versioned changes use Alembic via `scripts/migrate_db.ps1`. Supply `MEMORA_MIGRATION_DATABASE_URL` through a protected environment/secret store and set `MEMORA_MIGRATION_TARGET` to the exact expected database name. The command and Alembic environment check the URL name and PostgreSQL `current_database()` before migration work.
- [ ] Alembic creates the current schema on an empty database from the baseline plus its cyclic-foreign-key revision. For an existing database, compare its schema with the complete current head and obtain approval before stamping or upgrading it; do not run `init_db.py` against a production database.
- [ ] Run backups with restricted access to the dump and credential source. `scripts/backup_db.ps1` requires an explicit database name and exact confirmation, verifies `current_database()` with `psql`, invokes `pg_dump -F c`, checks the native exit code, verifies the archive with `pg_restore --list`, and restores the prior process `PGPASSWORD` value in `finally`.
- [ ] **Restore is destructive to the selected target.** `scripts/restore_db.ps1` requires a target database, an exact repeated target confirmation, a readable archive, a `psql` `current_database()` identity check, and explicit override switches for non-test, configured, or production-like targets. It still invokes `pg_restore --clean --if-exists`, which drops existing objects in that database before restoring. Do not run it except against a separate test/recovery database or during separately approved disaster recovery.
- [ ] Practice restore and application verification in a non-production database; record the recovery point and recovery time.

### AI services and model assets

- [ ] Install and start a compatible local Ollama service and pull the configured model (`OLLAMA_MODEL`, default `qwen2.5:3b`). Confirm `/api/tags` lists it and test a generation before accepting traffic.
- [ ] Configure `OLLAMA_URL` and `OLLAMA_TIMEOUT` for the service environment. Generation can take tens of seconds; the current synchronous request path can hold an API worker while inference runs.
- [ ] Provide access to `sentence-transformers/all-MiniLM-L6-v2` (`EMBEDDING_MODEL`, default) during initial download, or pre-warm its model cache. It produces normalized 384-dimensional embeddings. Offline startup requires the complete compatible model files to be cached.
- [ ] Verify model loading and a sample embedding before traffic. The benchmark and prior live checks loaded from local cache; Hugging Face metadata requests failed in the restricted network but cached inference worked.

### Application launch and verification

- [ ] Build frontend assets: `cd frontend; npm ci; npm run lint; npm run build`.
- [ ] Serve `frontend/dist` from the approved static host/reverse proxy over HTTPS; verify the configured API URL and CORS origin.
- [ ] Install backend dependencies and run `cd backend; .\venv\Scripts\python.exe -m pytest tests -v` in the release environment.
- [ ] After schema approval, launch the backend with the project venv, for example `cd backend; .\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1`. Bind to a private interface behind TLS termination, not a public interface without an ingress/security plan.
- [ ] Verify `/health`, `/api/status`, auth bootstrap status, login, ticket intake, reviewer approval/rejection, memory audit, and dashboard counts against a non-production dataset.
- [ ] Keep one worker unless rate limiting is moved to shared storage. The current sliding-window limiter is in-memory per process; multiple workers do not share counters.
- [ ] Ensure the initial administrator is bootstrapped only in a controlled first-run window. PostgreSQL bootstrap requests acquire a transaction-scoped advisory lock before the empty-users check; rate limiting remains per-process.
- [ ] In production, `/docs`, `/redoc`, and `/openapi.json` are disabled at app construction. Confirm the deployed environment sets `MEMORA_ENV=production`; development retains these endpoints.
- [ ] Confirm backup/restore ownership, alerting, disk capacity, model availability, and rollback/incident contacts before public release.

## Verified configuration inventory

The local `backend/.env` was inspected for **variable names only**. `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, and `DB_NAME` are present. `MEMORA_ENV`, `MEMORA_JWT_SECRET`, `MEMORA_JWT_EXPIRE_MINUTES`, `CORS_ORIGINS`, `EMBEDDING_MODEL`, `OLLAMA_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT`, and `LOG_LEVEL` are absent and therefore currently use development behavior or code defaults where defined. This local configuration is not evidence that production configuration is ready. The frontend example defines `VITE_API_BASE_URL`.

## Agents and ticket lifecycle

1. **Ticket Analysis Agent:** weighted rule classification into Account Access, Hardware Issue, Network Issue, Software Issue, Website Performance, or General Support; assigns priority and extracts entities/symptoms. Explicit valid ticket priority is preserved by the orchestration/API path.
2. **Memory Retrieval Agent:** normalizes issue text, embeds it with Sentence Transformers, and compares against verified memories only. The retrieval threshold is `0.75`; candidate ranking is an in-process scan.
3. **Solution Agent:** reuses a retrieved verified memory, otherwise calls Ollama (`qwen2.5:3b` by default), validates output, retries once after validation failure, then uses a human-investigation fallback.
4. **Verification Agent:** automatically recommends only verified-memory solutions at/above `0.78`. Ollama and fallback solutions require human review.
5. **Orchestrator/API persistence:** stores the ticket, solution, agent activity stages, and any memory reuse audit. A human reviewer can edit and approve or reject. Approval resolves the ticket and creates a verified memory or updates a sufficiently similar verified memory (duplicate threshold `0.85`), recording a `MemoryAudit`. Rejection records its reason and leaves memory unchanged. Later verified-memory reuse increments usage and records a reuse audit.

## Benchmark evidence and limits

The latest benchmark was run on 2026-12-16 using `experiments/evaluate_pipeline.py` and `dataset/it_helpdesk_eval.json`: 10 synthetic verified memories and 24 labeled tickets (15 expected matches, 9 novel negatives). Fresh run: **14 TP, 0 FP, 9 TN, 1 FN; precision 1.0000; recall 0.9333; F1 0.9655; retrieval accuracy 0.9583; false-positive rate 0.0000; category accuracy 1.0000; mean 29.70 ms**.

The script uses isolated in-memory SQLite and the real cached SentenceTransformer model. Its per-ticket time measures classification, embedding/retrieval, and verification; **it does not call the Solution Agent or include Ollama generation**. A separate one-prompt local Ollama measurement on 2026-12-16 took **38,724 ms** and passed generation validation. That is a single synthetic sample, not a latency distribution or production SLO. Synthetic data, small sample size, local hardware, warm model cache, and absence of production concurrency limit generalization.

## Remaining known limitations

- In-memory per-process rate limiting; no shared limiter for multiple workers.
- Python cosine scan over verified memories (`O(N)`); no `pgvector` index.
- Synchronous Ollama generation can take tens of seconds; no background job queue.
- The legacy initializer in `backend/migrations.py` is additive but not versioned; invoke it only for explicitly confirmed local development targets. Normal app startup no longer calls it.
- JWT secret must be configured persistently in production; development without it creates an ephemeral key and invalidates sessions on restart.
- First-admin bootstrap uses a PostgreSQL transaction-scoped advisory lock; the Phase 9 two-request concurrency test passed against an isolated PostgreSQL database.
- Synthetic benchmark is small and does not measure full generation-to-review latency or production traffic.
- The frontend has lint/build scripts but no configured automated UI test runner. In-app browser attempts against the local dev server timed out, so browser workflows still need a manual run in an environment that can access the local server.
- No public deployment or production restore has been performed or approved.

## Phase 8 hardening and migration proposal

The initial administrator race is serialized by a PostgreSQL transaction-scoped advisory lock. This depends on bootstrap workers sharing the same PostgreSQL database; SQLite test mode does not provide cross-process coordination.

Phase 8 validation history: production-mode import with test-only environment values confirmed `/docs`, `/redoc`, and `/openapi.json` are disabled. Frontend lint and production build passed. At that phase no separate PostgreSQL test database was available, so backup/restore were not run. The local browser attempt against SQLite timed out; browser workflows remain unverified.

Alembic is configured in `backend/alembic.ini` with an initial generated baseline and a follow-up revision for the two cyclic foreign keys. Use one reviewed revision per schema change, review both forward and downgrade operations, test on disposable databases, and add CI migration tests from empty and previous-version schemas. For an existing deployment, audit schema drift before one-time head stamping; stamping changes the Alembic version table and requires separate approval. Prefer expand-and-contract changes for rolling releases.

Phase 9 removes schema changes from normal startup. `scripts/start_backend.ps1` launches Uvicorn only. `scripts/init_local_db.ps1` invokes the legacy additive initializer with an exact target confirmation for local development. `scripts/migrate_db.ps1` invokes Alembic with explicit migration URL and target environment variables; it fails if either is missing or their database names differ. The Alembic environment verifies `current_database()` before running PostgreSQL migrations.

### Phase 9 verification results

- All PostgreSQL experiments used `memora_ai_test`. The separately approved restore target `memora_ai_restore_test` was created, restored into, compared, and then dropped. No connection was made to `memora_ai`. The opt-in concurrency test accepts `MEMORA_TEST_DATABASE_URL` only when its database component is exactly `memora_ai_test`; its runner also pins `DATABASE_URL` to the same value.
- Alembic applied revisions `6c58a36e8f0f` and `f9c8b2a7d601` to the empty test database. `alembic check` reported **No new upgrade operations detected**. The final test database has seven application tables plus `alembic_version`; application row counts are zero after cleanup.
- Two simultaneous HTTP bootstrap requests on separate PostgreSQL connections returned **201** and **403**. Exactly one Administrator was observed, and the test account/audit row were removed.
- A `pg_dump -F c` archive of `memora_ai_test` passed the `pg_restore --list` readability check. Restore to `memora_ai_restore_test` completed. All eight tables’ names, columns/types/nullability, primary keys, foreign keys, indexes, and per-table row counts matched (one temporary user, one temporary ticket, all other application tables empty, and one Alembic version row). The fixture rows and restore target were cleaned up after comparison.
- Failure-path checks refused an invalid archive and a simulated `pg_dump` exit code **23**; both scripts restored the previous process credential value, and the backup failure path left no partial archive.
- Backend regression: **30 passed, 1 skipped**. The skipped test is the opt-in PostgreSQL concurrency test, which was run separately and **passed (1 passed)**. Focused migration-startup tests: **2 passed**. Frontend lint and production build passed.
- An initial Alembic run exposed a transaction-boundary issue: the `current_database()` identity query left SQLAlchemy’s autobegun transaction active, so migration DDL was rolled back when the connection closed. The environment now commits that read transaction before Alembic opens its migration transaction. Schema parity then identified the cyclic foreign keys omitted by baseline autogeneration; a follow-up revision adds them, and `alembic check` now passes.

No production schema changes, public deployment, or downgrade/restore operation against an existing database was performed. Existing database adoption still requires schema comparison and separate approval before Alembic head stamping or upgrade.

For multiple API workers, replace the local sliding-window limiter with a shared Redis-backed limiter using atomic Lua or equivalent atomic operations. Key by endpoint scope and carefully defined client identity, apply TTLs, define behavior during Redis outage, and trust forwarded client IP headers only from a configured proxy. Keep one API worker until the shared implementation is built and tested.
