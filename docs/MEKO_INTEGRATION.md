# Meko Cloud Integration

## Architecture and boundaries

Meko Cloud is the primary AI memory provider. PostgreSQL remains the operational source of truth for users, tickets, solutions, roles, human reviews, security events, agent activity, local audit history and Meko write delivery. Existing `collective_memories` rows are preserved and searched only as a fallback when Meko has no reusable approved result or is unavailable.

```mermaid
flowchart LR
  UI[React + Vite] --> API[FastAPI]
  API --> A[Ticket Analysis Agent]
  A --> O[MEMORAOrchestrator]
  O --> C[Meko MCP context_search]
  C --> K[Meko Knowledge Base search]
  O -->|no approved Meko match / outage| P[(PostgreSQL legacy memory fallback)]
  O --> S[Solution Agent / Ollama]
  S --> V[Verification Agent]
  V --> H[Human review]
  H -->|approved| T[(PostgreSQL transaction + audit + outbox)]
  T --> W[Meko outbox worker]
  W --> M[Meko memory_add]
  M -->|optional, one-way| X[Meko memory_promote]
  API --> D[(PostgreSQL operational data)]
```

## Runtime path

1. The existing Ticket Analysis Agent classifies the incoming ticket.
2. `MEMORAOrchestrator` calls Meko `context_search` with `force_source=auto` before solution generation.
3. When the context result does not include usable memory hits, the orchestrator calls `memory_search` to confirm the memory bucket. It separately calls `knowledgebase_search` for documentation context.
4. An Meko result is reused only when its metadata identifies `source=MEMORA-AI`, `memora_verified=true`, and `review_status=approved`, has a numeric similarity score at or above the configured 0.75 threshold, contains a solution, and does not conflict with the classified category. Meko conversation hits and unverified/private unrelated memories are never treated as approved solutions.
5. If no result passes, verified PostgreSQL legacy memories are used as fallback. Activity details distinguish `meko_memory`, `postgres_fallback`, and `none`; local fallback is not represented as a Meko hit.
6. The existing Solution and Verification Agents retain their human review safeguards. Knowledge Base search text is supplied as untrusted context, not as a verified solution.
7. Approval writes the local Solution, local CollectiveMemory create/update, audit event, ticket status and one outbox row in a single PostgreSQL transaction.
8. A background worker sends the approved learning using Meko `memory_add`. It searches for a stable MEMORA source marker before retrying. If promotion is enabled, it then calls `memory_promote` and records whether shared visibility was confirmed.

## MCP tools and schema behavior

The client uses the official `mcp` Python SDK Streamable HTTP client and discovers `list_tools()` at runtime. It filters optional arguments to the live server's actual `inputSchema` and refuses a call if a live schema requires an unprovided field. Supported operations in this integration are:

| Meko tool | MEMORA use |
| --- | --- |
| `context_search` | Primary ticket context retrieval across memory, knowledge base and conversations; conversation bucket is not reused as a solution. |
| `memory_search` | Direct memory-source confirmation and outbox reconciliation. |
| `knowledgebase_search` | Search indexed reference documents for untrusted generation context. |
| `memory_add` | Store human-approved solution with a stable source marker and metadata. |
| `memory_update` | Replace a previously exported Meko memory when the same PostgreSQL legacy memory is revised. |
| `memory_promote` | Optional move of a human-approved private memory into shared knowledge. It is one-way and requires datapack owner/maintainer permission. |
| `datapack_describe` | Authenticated read-only connection/datapack check from `/api/integrations/meko/status`. |
| `conversation_create`, `conversation_add_message` | Client wrappers are present, but not invoked automatically. Meko may extract memories from saved conversation turns, which could duplicate or bypass the curated approval path. |

The MCP API key is sent only as an `Authorization: Bearer` header with a `User-Agent`. It is never included in logs or response models. The configured MCP package is constrained to the SDK v1 API currently used by the implementation (`mcp>=1.30,<2`). The project venv now has MCP SDK 1.30.0 installed. Its `streamablehttp_client(url, headers, timeout, sse_read_timeout)` and `ClientSession.call_tool(name, arguments)` signatures were inspected directly.

Meko documentation says `memory_add` stores text as written and does not deduplicate. `memory_promote` moves an item from private memory into shared knowledge and removes its private copy. See the [Meko MCP tools reference](https://docs.mekodata.ai/reference/mcp-server/) and [official MCP Python SDK transport documentation](https://py.sdk.modelcontextprotocol.io/client/transports/).

## Configuration

Set these in ignored `backend/.env` or a protected environment/secret manager. `.env.example` contains only placeholders:

```dotenv
MEKO_ENABLED=true
MEKO_API_KEY=<protected value>
MEKO_MCP_URL=https://mcp.mekodata.ai/mcp
MEKO_DATAPACK_ID=75508a37-b7c0-49c9-9b4a-64a802e1d3a3
MEKO_TIMEOUT=8
MEKO_SEARCH_KNOWLEDGE_BASE=true
MEKO_PROMOTE_APPROVED_MEMORIES=false
```

`MEKO_ENABLED` without a key remains disabled. The public health/status response reports only configuration/readiness state, never the key. An authenticated `/api/integrations/meko/status` check discovers tools, describes the exact configured datapack and reports outbox counts. The protected key is configured locally and live discovery has passed; it must not be pasted into chat or logs.

Promotion defaults off. Before enabling it, verify in the Meko portal that the API-key owner has owner/maintainer access to datapack `MEMORA-AI` and that approved solutions are meant to be visible in shared knowledge. Promotion errors remain queued for retry; a local approval is never rolled back.

## Outbox, deduplication and retry semantics

`meko_memory_outbox` is introduced by Alembic revision `a31df47e9c20`. Stable source markers are based on local ticket and memory identifiers; a unique key prevents enqueuing the same approval event twice. Pending edits for one local memory are coalesced. Once a Meko memory ID is recorded, later revisions use `memory_update` instead of adding another memory. A retry searches for the marker before repeating `memory_add`, covering the common crash-after-acceptance window.

This is **at-least-once with reconciliation**, not exactly-once. Meko does not document idempotency for `memory_add`, and eventual search indexing can leave a small duplicate risk if the service accepted a write but the marker is not yet visible when a retry runs. The outbox retries with capped exponential delay and marks a row terminal `failed` after 10 attempts. The integration status endpoint exposes pending, retry, failed, succeeded and shared counts. No endpoint currently requeues terminal failed rows; operator repair is a remaining limitation.

## Migration and test database safety

Normal FastAPI startup does not apply migrations. The new revision only creates the outbox and its indexes; it does not alter or delete existing tickets, users, solutions or memories. Revision `a31df47e9c20` is applied and verified on `memora_ai_test`; `current_database()` returned that exact name, the Alembic revision matches, and `meko_memory_outbox` exists. No migration or integration write was made to `memora_ai`.

The explicit test-database command verifies database identity before running Alembic, which repeats the `current_database()` guard. The migration only adds the outbox table and indexes. Production application requires a separately reviewed migration and explicit operator approval.

## Current verification state

- Mocked Meko client, schema filtering, approved-result selection, PostgreSQL fallback, and outbox success/retry tests are in `backend/tests/test_meko_integration.py`.
- MCP SDK 1.30.0 is installed in the project venv and declared in `requirements.txt`. Live tool discovery and read-only `datapack_describe`/`context_search` passed on 2026-12-19.
- Live response inspection identified the issue: `memory_search` returns the content under `memory`, and `context_search` nests the buckets under `results.memory`. The client parser previously ignored both shapes. `extract_search_hits` now handles these live envelopes, and Meko searches use a structured `Title`/`Category`/`Problem` query matching the approved-memory serialization. The reuse threshold was not lowered.
- A controlled browser workflow completed: Ticket A #9 had no eligible memory, generated an Ollama suggestion, was human-approved, and its outbox delivery succeeded after one retry. Meko returned the approved memory ID `d1a250ae-5f1b-4214-8ece-537a40167e8a`.
- Ticket B #10 retrieved that exact Ticket A memory from Meko at cosine similarity `0.8337539661`; activity metadata recorded `memory_source=meko_memory` and `local_fallback_used=false`. PostgreSQL fallback was not used for Ticket B.
- `datapack_describe` verified the configured datapack. After the test it reported two private memories, zero collective/shared memories and zero Knowledge Base files. Promotion was not called; `shared=false`.
- The outbox Alembic migration is applied only on `memora_ai_test`. The backend's default `DB_NAME` is not that test target; do not run the application workflow until its process connection is explicitly set to `memora_ai_test` and identity-checked.
- The synthetic 36-ticket dataset validates offline. A bounded two-ticket live workflow and three-query retrieval probe were run; the full 36-ticket live benchmark remains unrun. See the repository-root `BENCHMARK_REPORT.md` for scope and measured timings.
- Existing local CollectiveMemory records were not modified. The controlled Ticket A approval added one new local verified memory and outbox row in `memora_ai_test`; application retrieval also read local records without selecting them for Ticket B.
