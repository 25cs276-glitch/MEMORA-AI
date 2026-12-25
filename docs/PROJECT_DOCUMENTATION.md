# MEMORA AI — Never Solve It Twice (Technical & Hackathon Documentation)

**Theme:** Agentic Support · **Type:** Website application · **Team:** Thangaraj E, Thanusri A

## 1. Project Abstract

**MEMORA AI — Never Solve It Twice** is a collective-intelligence IT support website application designed to solve recurring technical issues through verified collective memory. It supports Meko Cloud as an optional primary remote provider alongside PostgreSQL/Neon operational storage, FastEmbed (`sentence-transformers/all-MiniLM-L6-v2` ONNX) semantic embeddings, PostgreSQL full-text lexical fallback when embeddings are unavailable, zero-cost OpenRouter free-tier cloud AI (`google/gemma-4-26b-a4b-it:free` with `$0` `openrouter/free` fallback, `MEMORA_ALLOW_PAID_AI=false`), and optional local Ollama (`qwen2.5:3b`) inference for development. Four specialized agents classify issues, retrieve approved memories, generate validated solutions when needed, verify provenance, and require human reviewer approval before new knowledge is stored.

---

## 2. Problem Statement

Traditional IT helpdesks and generic AI chatbots suffer from three major limitations:
1. **Repeated Effort:** Support agents repeatedly troubleshoot identical campus or organizational issues (Wi-Fi drops, password lockouts, printer jams, VPN timeouts).
2. **Unverified AI Hallucinations:** Generic LLM chatbots provide unverified, repetitive, or unsafe troubleshooting steps without organizational accountability.
3. **Knowledge Loss:** Resolutions remain trapped inside closed ticket threads instead of becoming structured, searchable institutional knowledge.

---

## 3. Proposed Solution & Innovation

MEMORA AI combines a coordinated multi-agent Python backend, three-tier verified memory retrieval, laptop-independent free-tier Cloud AI (`OpenRouter`) or optional local `Ollama`, role-based human review, and non-destructive memory auditing:
- **Every approved solution becomes reusable intelligence for future tickets.**
- **AI-generated solutions are never auto-trusted** (`VerificationAgent` enforces `needs_human_review` for all LLM/fallback outputs and uncalibrated lexical rank matches).
- **Cloud-resilient lexical intelligence:** Even when vector embeddings are disabled (`MEMORA_EMBEDDINGS_ENABLED=false`), exact repeated tickets reuse verified solutions while strict lexical guards prevent confusing distinct error codes, ports, commands, flags, or negations.
- **Conflicting solution protection:** Concurrent and duplicate memory creation is serialized via PostgreSQL advisory locks (`pg_advisory_xact_lock`) and requires explicit reviewer confirmation (`409` conflict flow) before creating distinct or conflicting memories.
- **Human reviewers retain full control** to edit, approve, or reject solutions with full attribution and revision history.

---

## 4. System Architecture

```mermaid
flowchart LR
    UI["React + Vite Frontend (7 Pages, Vercel)"] -->|JWT HTTPS| API["FastAPI REST API & RBAC (Render)"]
    API --> Orch["MEMORA Orchestrator"]
    Orch --> A1["1. Ticket Analysis Agent"]
    Orch --> A2["2. Memory Retrieval Agent"]
    Orch --> A3["3. Solution Agent"]
    Orch --> A4["4. Verification Agent"]
    A2 -->|Optional Primary| MK["Meko Cloud MCP"]
    A2 -->|Vector or Lexical Fallback| PG[("PostgreSQL / Neon")]
    A2 <-->|ONNX 384-d Embeddings| FE["FastEmbed (all-MiniLM-L6-v2)"]
    A1 & A3 <-->|Local or Private HTTPS Proxy| OL["Ollama (qwen2.5:3b)"]
    API <-->|Operational records, audit, outbox| PG
    PG -->|Approved learning outbox| MK
```

---

## 5. Agent Architecture

```mermaid
flowchart TD
    T["Ticket Title, Description, Category, Priority"] --> TAA["Ticket Analysis Agent (Rules + optional Ollama JSON)"]
    TAA -->|"Category, Priority, Entities, Symptoms"| MRA["Memory Retrieval Agent"]
    MRA -->|"Meko Approved OR Cosine >= 0.75 OR Exact Lexical Match"| SA["Solution Agent"]
    MRA -->|"No Match / Conflict"| SA
    SA -->|"Memory Reuse OR Validated Ollama OR Human Fallback"| VA["Verification Agent"]
    VA -->|"Verified Memory >= 0.78 / Meko / Exact Match"| REC["Recommended Solution (Open)"]
    VA -->|"Generated / Text Rank / Low Similarity / Fallback"| REV["Needs Human Review"]
    REV -->|"Reviewer Approves / Edits"| CM["Create or Reuse Verified Memory + MemoryAudit"]
    REV -->|"Reviewer Rejects"| REJ["Record Rejection Reason (No Memory Stored)"]
```

---

## 6. Database Schema Diagram

```mermaid
erDiagram
    USERS ||--o{ TICKETS : creates
    USERS ||--o{ SOLUTIONS : reviews
    USERS ||--o{ COLLECTIVE_MEMORIES : approves
    USERS ||--o{ MEMORY_AUDITS : performs
    USERS ||--o{ SECURITY_AUDIT_LOGS : triggers
    TICKETS ||--o{ SOLUTIONS : has
    TICKETS ||--o{ AGENT_ACTIVITIES : logs
    TICKETS }o--o| COLLECTIVE_MEMORIES : matches
    COLLECTIVE_MEMORIES ||--o{ MEMORY_AUDITS : tracks

    USERS {
        int id PK
        string username UK
        string email UK
        string full_name
        string password_hash
        string role
        boolean is_active
    }
    TICKETS {
        int id PK
        string title
        text description
        string category
        string priority
        string status
        int matched_memory_id FK
        int created_by FK
    }
    SOLUTIONS {
        int id PK
        int ticket_id FK
        text solution_text
        string source
        float similarity_score
        string generation_method
        boolean verified
        string review_status
        text rejection_reason
        int reviewed_by FK
    }
    COLLECTIVE_MEMORIES {
        int id PK
        string title
        text problem_pattern
        string category
        text solution
        int confidence
        boolean verified
        json embedding
        int source_ticket_id FK
        int approved_by FK
        int usage_count
    }
    MEMORY_AUDITS {
        int id PK
        int memory_id FK
        int ticket_id FK
        string action
        text previous_solution
        text new_solution
        float similarity_score
        string actor_name
    }
    AGENT_ACTIVITIES {
        int id PK
        int ticket_id FK
        string agent_name
        string action
        string status
        float duration_ms
        text error_message
        json details
    }
```

---

## 7. Use-Case Diagram

```mermaid
flowchart LR
    RU["Regular User"] --> UC1["Submit Support Ticket"]
    RU --> UC2["Track Own Tickets & Solutions"]
    SA["Support Agent"] --> UC3["Filter & Triage All Tickets"]
    SA --> UC4["Search Collective Memories"]
    SA --> UC5["Propose Unverified Memory"]
    RV["Reviewer"] --> UC6["Review, Edit & Approve Solutions"]
    RV --> UC7["Reject Solutions with Reason"]
    RV --> UC8["Verify & Audit Collective Memories"]
    AD["Administrator"] --> UC9["Manage Users & Roles"]
    AD --> UC10["Inspect Security Audit Logs & Config"]
```

---

## 8. Data-Flow Diagram

```mermaid
sequenceDiagram
    participant U as User / Frontend
    participant API as FastAPI + RBAC
    participant O as Orchestrator
    participant DB as PostgreSQL
    participant OL as Ollama (qwen2.5:3b)

    U->>API: POST /api/tickets (Bearer JWT)
    API->>O: process_ticket(title, desc, category, db)
    O->>O: TicketAnalysisAgent.analyze_ticket()
    O->>DB: MemoryRetrievalAgent queries verified memories
    alt Verified Memory >= 0.75
        O->>O: SolutionAgent reuses Collective Memory
    else No Verified Match
        O->>OL: SolutionAgent generates numbered steps + escalation
    end
    O->>O: VerificationAgent validates threshold (>= 0.78) & source
    API->>DB: Save Ticket, Solution, AgentActivities (atomic commit)
    API-->>U: Analysis, Solution, Source, Verification & Stage Timings
```

---

## 9. API Documentation

Interactive Swagger/OpenAPI documentation is available at `http://127.0.0.1:8000/docs`.

| Group | Method & Path | Access | Description |
| :--- | :--- | :--- | :--- |
| Health | `GET /`, `GET /health`, `GET /api/status` | Public | Liveness, DB check, Ollama status |
| Auth | `GET /api/auth/bootstrap-status`, `POST /api/auth/bootstrap` | Public (first run) | Initialize first Administrator |
| Auth | `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me` | Public / Auth | Registration, JWT login, profile |
| Tickets | `POST /api/tickets`, `GET /api/tickets`, `GET /api/tickets/{id}`, `PATCH /api/tickets/{id}` | Authenticated | Intake, filtering, detail, status updates |
| Review | `POST /api/tickets/{id}/feedback`, `GET /api/reviews/pending`, `GET /api/reviews/history` | Reviewer / Admin | Approve, edit, reject, audit history |
| Memories | `GET /api/memories`, `GET /api/memories/search`, `GET /api/memories/{id}`, `POST /api/memories` | Auth / Staff | Semantic search, detail + audit revisions |
| Telemetry | `GET /api/dashboard/stats`, `GET /api/activities`, `GET /api/tickets/{id}/activities` | Authenticated | Live DB analytics & execution timeline |
| Admin | `GET/POST /api/admin/users`, `PATCH /api/admin/users/{id}`, `GET /api/admin/config`, `GET /api/admin/audit-logs` | Admin / Staff | RBAC user management & audit trail |

---

## 10. Installation Guide

See [README.md](../README.md) for exact Windows setup, migration, backup, and restore commands.

---

## 11. Testing Report

### Automated Test Suite (`pytest`)
- **Latest consolidated release validation (2026-12-24, targeted batches across `memora-final-consolidation`):**
  - Offline/unit/privacy/Ollama/E2E/Meko-reconciliation batch (`MEKO_ENABLED=false`, `-k "not postgres"`): **105 passed, 3 deselected, 0 failed, 0 warnings**.
  - Meko MCP integration & lifecycle (`test_meko_integration.py`, `test_meko_memory_lifecycle.py`, `-W error::DeprecationWarning`): **19 passed, 0 warnings**.
  - FastEmbed ONNX & cloud-mode fallback (`test_fastembed.py`, `test_cloud_mode.py`): **10 passed, 0 failed**.
  - API integration & duplicate-memory checks (`test_api_integration.py`, `test_duplicate_memory.py`): **14 passed** in prior security/integration batch (`37 passed` total with `test_security_audit.py` and `test_meko_*`).
  - Opt-in native PostgreSQL full-text search & outbox worker concurrency (`memora_text_search_test`): **8 passed** (`7` in `test_text_memory_postgres.py` + `1` in `test_meko_reconciliation.py`).
  - Frontend (`frontend/`): `oxlint` (**0 warnings, 0 errors**), `node --test tests/*.test.mjs` (**17 passed, 0 failed**), `vite build` (**succeeded**, 733ms).
  - **OpenRouter Cloud AI & regression verification (`2026-12-25`):**
    - `test_cloud_ai_openrouter.py`, `test_ollama_integration.py`, `test_security_audit.py`, `test_e2e_workflows.py` (`MEKO_ENABLED=false`): **37 passed, 0 failed, 0 warnings**.
    - Frontend (`oxlint` 0 warnings/errors, `node --test` **17 passed**, `vite build` succeeded in `860ms`).

### Retrieval & Classification Benchmark (`experiments/evaluate_pipeline.py`)
The recorded prior run used the then-current `dataset/it_helpdesk_eval.json` (**10 verified college IT memories, 24 labelled evaluation tickets: 15 positive paraphrase matches, 9 novel negatives**) using real `sentence-transformers/all-MiniLM-L6-v2` embeddings at retrieval threshold `0.75`:
- **Precision:** `1.0000` (14 TP, 0 FP)
- **Recall:** `0.9333` (14 TP, 1 FN)
- **F1 Score:** `0.9655`
- **Retrieval Accuracy:** `0.9583` (`23/24`)
- **False Positive Rate:** `0.0000` (`0/9`)
- **Category Classification Accuracy:** `1.0000` (`24/24`)
- **Average Processing Time:** `29.70 ms` per ticket on the latest reproduced run (2026-12-16; analysis + embedding/retrieval + verification)

The benchmark does **not** run Ollama or the Solution Agent; its processing time is not full ticket-to-solution latency. A separate single synthetic Ollama generation sample took `38,724 ms` and passed validation. See [RELEASE_READINESS.md](RELEASE_READINESS.md) for the production checklist, verified environment inventory, lifecycle, and limitations.

*Dataset Limitation:* These are PostgreSQL-only historical figures, not Meko results. The current synthetic dataset has 36 labeled tickets; see [MEKO_BENCHMARK.md](MEKO_BENCHMARK.md) for live Meko methodology and the current unverified items.

---

## 12. Security, Real-World Applications & Future Scope

### Security Controls
- Bcrypt password hashing (`rounds=12`) and HS256 JWT authentication with configurable expiry (`MEMORA_JWT_EXPIRE_MINUTES`).
- Role-based access control across 4 roles (`Administrator`, `Reviewer`, `Support Agent`, `Regular User`).
- Strict customer isolation: `Regular User` accounts can read/update only their own tickets, cannot view unverified memories, and receive redacted payloads without internal rejection reasons, reviewer usernames, internal error strings, or Meko operational metadata.
- Privacy & PII redaction (`backend/privacy.py`): blocks accidental publication of customer PII or credentials (`email`, `phone`, `credential`, `token`, `api_key`, `ssn`, `personal_id`, `private_key`, `connection_string`) in human-approved solutions, redacts sensitive data before persisting `CollectiveMemory` or transmitting to Meko Cloud, and masks originating ticket titles and descriptions in customer-facing shared memory endpoints.
- Security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store` on `/api/*`).
- Advisory-locked first-admin bootstrap and duplicate-memory creation (`pg_advisory_xact_lock`).

### Real-World Applications
- University and college IT helpdesks (campus Wi-Fi, LMS/SSO login, lab software, classroom AV).
- Enterprise internal IT service desks (VPN, email client, hardware triage, onboarding).
- Managed service providers (MSPs) requiring audited human sign-off before adding troubleshooting steps to shared knowledge.

### Known Limitations
1. Rate limiting uses an in-memory sliding window (`SlidingWindowRateLimiter`), suitable for single-process local/Render deployment (use Redis for multi-worker scaling).
2. Semantic memory retrieval scans verified rows in Python (`O(N)` cosine similarity), which works for hundreds/thousands of memories but would benefit from `pgvector` indexing at 100k+ scale.
3. Initial Ollama cold-start generation can take 10–40 seconds depending on CPU/GPU hardware; cloud deployments require an HTTPS private proxy (`scripts/ollama_proxy.py`) or `MEMORA_OLLAMA_ENABLED=false`.

---

## 13. Future Scope

1. PostgreSQL `pgvector` HNSW index for sub-millisecond vector search at large scale.
2. Async background job queue (e.g., Celery / Dramatiq / arq) for non-blocking LLM generation notifications.
3. Redis-backed distributed rate limiting for horizontal multi-worker scaling.
4. Automated memory staleness alerts and SSO / SAML integration for enterprise/university identity providers.

## 14. Meko Primary Memory Integration Status

The runtime code now calls `context_search` before solution generation and uses `knowledgebase_search` for reference context. It falls back to PostgreSQL verified memories when Meko is not configured, unavailable, or has no explicitly MEMORA-approved match. Approved solutions are persisted in PostgreSQL with audit records and a transactional outbox for Meko `memory_add`; memory updates use the recorded Meko ID. Optional sharing uses Meko `memory_promote` and is disabled by default because it is one-way and requires datapack owner/maintainer rights.

Revision `a31df47e9c20` adding `meko_memory_outbox` is applied and verified only on `memora_ai_test`; no migration or integration write was made to `memora_ai`. MCP SDK 1.30.0 is installed. The local configuration has Meko enabled but no populated API key, so live datapack discovery, memory writes, promotion, and repeat-ticket retrieval remain unverified. The backend's default database is not `memora_ai_test`; set and verify the process database target before any integration writes. Mocked tests pass; see [Meko integration](MEKO_INTEGRATION.md).

## Operational recovery reference

The backup and restore scripts require PostgreSQL client tools on PATH and use the local protected configuration. Keep backup archives in restricted storage and record their creation time and retention policy.

For a test database backup, first confirm the intended server and database. The script checks database identity before dumping and checks archive readability.

```powershell
.\scripts\backup_db.ps1 -DatabaseName memora_ai_test -ConfirmDatabaseName memora_ai_test
```

A readable archive alone does not establish recoverability. Restore only to an isolated recovery target after confirming its identity and obtaining authorization for any required database creation. The restore script uses clean mode and can remove objects in its target. Never target the original memora_ai database under this project’s restrictions.

After an authorized recovery exercise, verify schema revision, record counts and representative application reads. Record elapsed recovery time and the backup timestamp. For an application rollback, stop traffic, retain diagnostic evidence and return to the previously approved application release. Schema rollback requires a separate reviewed recovery plan and a verified backup. Do not run migrations automatically during startup.

## Challenge 2 handoff

Team members are Thangaraj E and Thanusri A. The demonstration shows how an approved fix can be retrieved for a later ticket.

The synthetic corpus contains 36 tickets and 10 reference memories. Its live benchmark has not completed as a population study. The recorded live pair took 79.359 seconds for the first ticket and 21.107 seconds for the repeat, with Meko similarity 0.8338. This is one exact repeat and includes service latency. Token counts, population precision and shared visibility are unverified. The separate Ticket #86 demonstration used PostgreSQL fallback at 89.89% similarity.

Meko's recorded write remained private. The evidence establishes reuse across ticket processing sessions, and shared access by other datapack members remains unverified. Local agent activities provide the recorded workflow evidence; they do not establish Meko Traces support.
