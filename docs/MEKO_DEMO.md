# MEMORA AI Codeathon Demo

## Preconditions

- The demo process must connect only to `memora_ai_test`. The outbox revision `a31df47e9c20` is applied there; verify `SELECT current_database()` before launching or writing. The default backend `.env` does not target this test database. Never use `memora_ai`.
- FastAPI and Vite are running, Ollama has `qwen2.5:3b`, and Sentence Transformers has loaded `all-MiniLM-L6-v2`.
- `MEKO_ENABLED=true`, the protected API key is configured locally (never pasted into chat), and live tool discovery confirms the required tools. Do not claim reuse until a Ticket B result carries the expected source marker.
- The configured Meko account has permission to search the datapack. Enable approved-memory promotion only after verifying owner/maintainer permission and sharing intent.
- Use synthetic ticket text and a dedicated demo account. No personal or real helpdesk data is needed.

## Demo sequence

1. Sign in and show the dashboard's primary provider, Meko connection result, Meko reuse count, PostgreSQL fallback count and outbox status.
2. Submit a synthetic first-time ticket. On its detail/activity page, show Ticket Analysis, the Meko `context_search` event, Knowledge Base search, Solution and Verification. A no-match ticket should invoke Ollama and route to human review; generated solutions are not auto-approved.
3. Open Human Review Center and approve a corrected solution as a Reviewer or Administrator. Show that the local ticket resolution, legacy audit record and Meko outbox row are committed together.
4. Wait for the outbox worker. Show succeeded status and the Meko memory ID. If promotion is enabled, show `shared=true`; otherwise describe it accurately as private and not yet shared across datapack members.
5. Submit a semantically similar second ticket. Its activity should identify `Meko Memory`, and its solution should be marked reused. Search the same wording in Memory Center to inspect the Meko memory and local audit history.
6. Submit a separate synthetic ticket and reject its suggestion with a specific reason. Show that rejection does not add a verified memory.
7. For outage behavior, disable Meko access in a local test configuration or use a controlled fake in a test environment. Show `meko_status=unavailable` and `PostgreSQL Fallback` only when a matching local verified memory exists. Restore Meko access and show the outbox retry state resolving.
8. Show role controls: a Regular User cannot approve/reject, and a Reviewer can review but cannot administer users.

Do not demonstrate timeout by changing production security settings or blocking a shared service. Use a local test instance and `memora_ai_test` for any database writes. Do not claim the approved solution was reused from Meko unless the second ticket response/activity explicitly reports `memory_source=meko_memory` and the Meko result carries the expected source marker.

## Short presentation outline

1. Problem: repeat support issues lose time and their solutions are forgotten.
2. Architecture: React/Vite, FastAPI, four agents, Meko primary AI memory, PostgreSQL operational state/fallback, local Ollama and embeddings.
3. Guardrails: verified-result metadata, category and score checks, verification agent, human approval and audit trail.
4. Live workflow: first ticket, approval and outbox delivery; repeat ticket retrieving the Meko learning.
5. Evidence: show current benchmark report and clearly separate measured Meko values from the historical PostgreSQL-only baseline.
6. Limitations: Meko search/write access, promotion rights, network latency, and clearly labeled PostgreSQL fallback. The outbox migration is verified on `memora_ai_test` only.

## Evidence and visuals

Use screenshots captured from a real, configured run. This repository does not include fabricated Meko screenshots or claim a live datapack run. See [Meko benchmark evidence](MEKO_BENCHMARK.md).

## Final demonstration checklist

Use the local startup instructions in the README and the dedicated test database only.

- [ ] Confirm the API health page and frontend load.
- [ ] Open the dashboard and note the current Meko connection status.
- [ ] Submit a synthetic new ticket and show the four agent activities.
- [ ] Review and approve the generated solution using a demo reviewer account.
- [ ] Check the outbox status and recorded Meko ID. A pending or failed write is not proof of remote storage.
- [ ] Submit the same synthetic issue again. Show the reported source and matching Meko ID if retrieval succeeds.
- [ ] Show a separate rejection with a reason and inspect the review history.
- [ ] Present BENCHMARK_REPORT.md and explain that the timings cover one pair only.

If a service is unavailable, show the recorded evidence and label it historical. Do not represent a PostgreSQL fallback as live Meko retrieval. Leave automatic promotion disabled.

## Challenge 2 evidence checklist

- [ ] Show the first ticket's generated solution and human review.
- [ ] Show the approved outbox record and its Meko identifier.
- [ ] Show the repeat ticket's source and compare its identifier to the stored record.
- [ ] Show agent activity details for both tickets.
- [ ] Explain that Ticket #86 used PostgreSQL fallback at 89.89%, while the separate recorded Meko pair scored 83.38%.
- [ ] Explain that private storage does not establish shared datapack visibility.
- [ ] Present the 36-ticket corpus and distinguish its offline validation from the one-pair live measurements.

If live retrieval fails, show the historical evidence and label the actual source. Do not lower the similarity threshold for the demonstration.
