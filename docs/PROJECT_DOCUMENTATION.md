# MEMORA AI — Technical Documentation

## 1. Project Abstract

**MEMORA AI (Collective Intelligence for AI Support)** is an enterprise and campus IT helpdesk platform designed to solve recurring technical issues through verified collective memory. Meko Cloud is the primary AI memory provider for context and Knowledge Base retrieval; existing PostgreSQL CollectiveMemory records remain preserved as fallback. PostgreSQL remains the operational store. The four agents classify issues, retrieve approved context, generate with local `Ollama` (`qwen2.5:3b`) when needed, verify recommendations, and queue human-approved learning for Meko.

---

## 2. Problem Statement

Traditional IT helpdesks and generic AI chatbots suffer from three major limitations:
1. **Repeated Effort:** Support agents repeatedly troubleshoot identical campus or organizational issues (Wi-Fi drops, password lockouts, printer jams, VPN timeouts).
2. **Unverified AI Hallucinations:** Generic LLM chatbots provide unverified, repetitive, or unsafe troubleshooting steps without organizational accountability.
3. **Knowledge Loss:** Resolutions remain trapped inside closed ticket threads instead of becoming structured, searchable institutional knowledge.

---

## 3. Proposed Solution

MEMORA AI combines a coordinated multi-agent Python backend, Meko-first retrieval, PostgreSQL operational state with preserved legacy-memory fallback, local open-source LLM inference (`Ollama`), role-based human review, and non-destructive memory auditing:
- **Every approved solution becomes reusable intelligence for future tickets.**
- **AI-generated solutions are never auto-trusted** (`VerificationAgent` enforces `needs_human_review` for all LLM/fallback outputs).
- **Human reviewers retain full control** to edit, approve, or reject solutions with full attribution and revision history.

---

## 4. System Architecture

```mermaid
flowchart LR
    UI["React + Vite Frontend (7 Pages)"] -->|JWT HTTPS/HTTP| API["FastAPI REST API & RBAC"]
    API --> Orch["MEMORA Orchestrator"]
    Orch --> A1["1. Ticket Analysis Agent"]
    Orch --> A2["2. Memory Retrieval Agent"]
    Orch --> A3["3. Solution Agent"]
    Orch --> A4["4. Verification Agent"]
    A2 -->|Primary context_search| MK["Meko Cloud MCP"]
    A2 -->|Fallback only| PG[("PostgreSQL operational data + legacy memories")]
    A2 <-->|Local embedding fallback| ST["all-MiniLM-L6-v2"]
    A3 <-->|Local Inference| OL["Ollama (qwen2.5:3b)"]
    API <-->|Operational records, audit, outbox| PG
    PG -->|Approved learning outbox| MK
```

---

## 5. Agent Architecture

```mermaid
flowchart TD
    T["Ticket Title, Description, Category, Priority"] --> TAA["Ticket Analysis Agent"]
    TAA -->|"Category, Priority, Entities, Symptoms"| MRA["Memory Retrieval Agent"]
    MRA -->|"Verified Memories >= 0.75"| SA["Solution Agent"]
    MRA -->|"No Match (< 0.75)"| SA
    SA -->|"Memory Reuse OR Validated Ollama OR Human Fallback"| VA["Verification Agent"]
    VA -->|"Memory Used & Score >= 0.78"| REC["Recommended Solution (Open)"]
    VA -->|"Generated / Low Similarity / Fallback"| REV["Needs Human Review"]
    REV -->|"Reviewer Approves / Edits"| CM["Create or Update Verified Memory + MemoryAudit"]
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

### Automated Test Suite (`pytest tests -v`)
- **27/27 tests passed** in the Phase 5 regression run (2026-12-16), across unit, RBAC security, transaction rollback, and pipeline integration tests (`backend/tests/`). This is an executed result for that run, not a claim that tests were rerun for every documentation change.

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

## 12. Known Limitations

1. Rate limiting uses an in-memory sliding window (`SlidingWindowRateLimiter`), suitable for single-process local deployment (not multi-node distributed deployment).
2. Semantic memory retrieval scans verified rows in Python (`O(N)` cosine similarity), which is fast for hundreds/thousands of memories but would benefit from `pgvector` indexing at 100k+ scale.
3. Initial Ollama cold-start generation can take 10–40 seconds depending on local CPU/GPU hardware.

---

## 13. Future Enhancements

1. PostgreSQL `pgvector` HNSW index for sub-millisecond vector search at large scale.
2. Async background job queue for non-blocking LLM generation notifications.
3. Automated memory staleness alerts and reviewer confidence decay over time.
4. SSO / SAML integration for university identity providers.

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
