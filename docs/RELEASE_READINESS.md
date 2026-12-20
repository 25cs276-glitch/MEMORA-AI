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

## Phase 10: Meko primary-memory integration implementation

The backend now contains an official-MCP-SDK client module, runtime tool-schema discovery and argument filtering, Meko-first orchestration, explicitly labeled PostgreSQL fallback, Meko-aware Memory Center search/detail, integration status endpoints, dashboard source/outbox metrics, and a transactional approved-learning outbox. Revision `a31df47e9c20` creates the outbox table only and has been applied and validated on `memora_ai_test`. No database operation was made against `memora_ai`.

The client only permits automatic reuse when the search hit includes MEMORA's own approval metadata (`source=MEMORA-AI`, `memora_verified=true`, `review_status=approved`) and a solution, suitable score and compatible category. Knowledge Base snippets remain untrusted generation context. `memory_promote` is disabled by default; enabling it requires verified datapack owner/maintainer rights and an explicit sharing decision. Conversation-add calls are not automatically enabled because Meko may extract durable memories from turns outside the curated approval pipeline.

### Phase 10 test and evidence state

- Project Python: 3.12; pytest 9.2.0; MCP SDK 1.30.0. The backend test suite completed **41 passed, 1 skipped**; frontend lint and production build passed. The 36-ticket synthetic dataset validation passed.
- PostgreSQL connectivity to `memora_ai_test` succeeded. The outbox migration is at Alembic revision `a31df47e9c20`, and the outbox table exists. The migration wrapper's `psql` dependency was replaced with its installed psycopg driver; both the wrapper identity guard and Alembic `current_database()` check target the test database.
- The initial default pytest discovery was stopped during collection after finding legacy root-level smoke files that can import the configured database or eagerly load model assets. To avoid any possible access to `memora_ai`, regression tests must be invoked as `pytest tests` and database tests must set only the verified `memora_ai_test` URL.
- Meko client/orchestration/outbox behavior has mocked tests plus live read/write probes. The protected key is configured locally. Live tool discovery, datapack description and `context_search` passed; one synthetic private `memory_add` was accepted, but follow-up retrieval did not verify Ticket A to Ticket B reuse and promotion remains disabled.
- The current corpus has **36 synthetic tickets and 10 synthetic reference memories** and its offline validation passed. The existing `evaluation_report.json` is a historical 24-ticket PostgreSQL-only report, not Meko evidence. The live benchmark has not been run; no current Meko retrieval precision, recall, latency, token count, or improvement metric is claimed. Benchmark seeding would write ten private synthetic references to the Meko datapack and requires explicit approval.
- The backend `.env` database target is not `memora_ai_test`; all future live workflow writes must run with a process-level test-database override and a verified `current_database()`. No connection, migration, or write was made to `memora_ai`. No restore, public deployment or GitHub push was performed.

### Verification rerun (2026-12-18)

- Full backend regression: **41 passed, 1 skipped**. Focused outbox duplicate/coalescing and retry tests: **2 passed**; these use test doubles and isolated SQLite, not live Meko/PostgreSQL writes.
- Frontend lint and production build passed. Offline validation confirmed the 36-ticket dataset; this was not a live benchmark.
- The ignored `backend/.env` has no populated Meko key. `MEKO_PROMOTE_APPROVED_MEMORIES` is false. Since the key is absent, live MCP discovery, `context_search`, `memory_add`, and Ticket A-to-Ticket B retrieval were not attempted.
- `memora_ai_test` returned the expected `current_database()` identity, Alembic revision `a31df47e9c20`, and outbox table presence. A process-only `DATABASE_URL` override was also verified read-only against `memora_ai_test`; the backend's default database target was not used. No benchmark seed writes were authorized or attempted.

### Live verification rerun (2026-12-19)

- Live Meko MCP discovery succeeded. The server exposes `context_search`, `memory_search`, `memory_add`, `memory_update`, `memory_promote`, `knowledgebase_search`, `datapack_describe`, and the other tools listed by runtime discovery.
- `datapack_describe` verified datapack `MEMORA-AI`. The read-only inventory showed the earlier synthetic memory was present in the private store. The prior apparent search failure came from client parsing that omitted the live `memory` item field and the nested `results.memory` bucket; query text also lacked the `Title`/`Category`/`Problem` structure used when storing memories. Both parsing and query formatting are fixed without lowering relevance thresholds.
- Browser end-to-end: Ticket A #9 was processed as a novel issue, generated with Ollama, then human-approved in Review Center. The approved outbox item succeeded after 2 attempts and recorded Meko memory ID `d1a250ae-5f1b-4214-8ece-537a40167e8a`.
- Browser end-to-end: Ticket B #10 retrieved that same ID from Meko at cosine similarity `0.8337539661`; the activity recorded `memory_source=meko_memory`, `local_fallback_used=false`, and Meko available. Ticket B status was `open` and its verified solution source was Meko Memory.
- The datapack reported two private memories, zero collective/shared memories, and zero Knowledge Base files after the controlled flow. Promotion remained disabled and was not called.
- Ollama is running and `qwen2.5:3b` passed a one-prompt generation check. Sentence Transformers loaded the cached embedding model and the backend `/health` endpoint passed with one worker bound locally.
- Updated-code targeted backend tests: **20 passed** (`test_meko_integration.py`, `test_verification_unit.py`, and `test_migration_startup.py`). Python compilation passed. The previously completed full suite was **43 passed, 1 skipped** before these focused additions. Frontend lint/build had passed and browser workflows were verified live.
- The small live benchmark measured one first-time ticket at **79,359 ms** (including Ollama generation) and one Meko-reused ticket at **21,107 ms**. Three additional read-only similarity probes were recorded. This is a one-pair functional measurement, not an SLO or statistically representative latency claim. The 36-ticket live run was not repeated.
- The original `memora_ai` database was not modified. Ticket, reviewer and outbox writes were confined to `memora_ai_test`, with `SELECT current_database()` checked before each controlled application write.

### Final verification rerun (2026-12-20)

- Complete backend suite: **45 passed, 1 skipped**.
- Frontend lint and production build: **passed**.
- Ollama: running and reachable with `qwen2.5:3b`.
- Demo backend and frontend: running locally on ports `8000` and `5173`.
- A process-only `DB_NAME=memora_ai_test` override was used for the demo backend. A separate identity check returned exactly `memora_ai_test`.
- The default local `.env` still targets `memora_ai`; it was not used for live demo writes. The demo process was explicitly pinned away from it.
- Meko promotion remains disabled.

### Release gate

**Local final demonstration: READY. Production release: NOT READY.** The critical Ticket A approval -> Meko `memory_add` -> Ticket B reuse acceptance flow is verified on `memora_ai_test`, and a bounded live benchmark is recorded in the root `BENCHMARK_REPORT.md`. Promotion remains disabled, so the tested learning is private to the configured Meko account. Production deployment remains gated on a separately approved production database migration, production secrets/CORS/HTTPS configuration, and deployment-specific verification. No production database operation, public deployment, commit, or GitHub push was performed.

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

## Finalization evidence — 2026-12-20

### Newly verified
- Frontend workflow rendering smoke tests: 3 passed, 0 failed. These cover required ticket fields and review and memory page headings. Interactive submission, decisions, authentication and role behavior remain unverified by these tests.
- Run from the repository root with `npm --prefix frontend test`.

### Existing evidence
- TEST_REPORT.md records the previous backend run of 45 passed and 1 skipped. It was not repeated.
- BENCHMARK_REPORT.md records one live synthetic first-time/repeat pair, 79,359 ms and 21,107 ms respectively, with confirmed Meko reuse for the repeat. This sample cannot establish general performance.
- Existing outbox implementation includes retry, stale processing recovery and source-marker reconciliation. Remote duplicate prevention remains best effort when search cannot find a previously accepted write.

### Pending independent review
- Security review remains pending, including authentication, authorization, environment configuration and sensitive logging.
- Production infrastructure, recovery objectives and migration approval remain unverified. No deployment, database operation or new live benchmark was performed in this finalization.

### Release classification
Local Demo Ready based on previously recorded local workflow evidence. Production deployment readiness remains unverified.

## Final handoff status

Classification remains Local Demo Ready on the strength of recorded local evidence. No new runtime tests, migrations, database operations or deployment were performed during documentation finalization.

Independent review remains pending for tracked secrets and other security concerns. Production infrastructure, operational ownership and migration approval also remain pending. The demonstration checklist is in docs/MEKO_DEMO.md.

## Challenge 2 completion status

The 36-ticket synthetic corpus and bounded live Meko reuse evidence are documented. A completed 30+ ticket live benchmark remains outstanding. Shared datapack visibility, conversation learning and Meko Traces remain unverified. Ticket #86 is PostgreSQL fallback evidence only.

Frontend source-label unit tests were added to distinguish Meko, PostgreSQL and unknown results. Browser interaction coverage remains pending because a local browser was unavailable and package installation could not reach the registry. Independent security review remains pending. No live writes, migrations or production deployment were performed.

## Final targeted regression status

Frontend tests (5 passed), lint and build passed. Selected backend tests passed (21 passed, 4 deselected). The complete database-backed suite and live acceptance were not run in this pass. No database identity was verified for writes, and no writes were attempted. Independent security review remains pending. Local Demo Ready remains based on historical workflow evidence.
