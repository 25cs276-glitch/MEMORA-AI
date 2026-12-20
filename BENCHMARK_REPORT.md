# MEMORA AI Bounded Live Benchmark

Date: 2026-12-19

## Scope and verdict

This is a small, live functional benchmark, not an SLO or representative performance study. It exercised one first-time ticket and one exact-repeat ticket through the browser, FastAPI, Ollama/Meko and the test PostgreSQL database. No benchmark-reference memories were seeded. The previous long 36-ticket live run was not repeated.

**Ticket A -> approval -> Meko write -> Ticket B retrieval: PASS.**

## Measured workflow

| Sample | Result | Pipeline time | Retrieval/generation detail |
|---|---|---:|---|
| Ticket A #9, first-time Software Issue | Ollama solution; human review required; Reviewer approved | 79,359 ms | Memory retrieval stage: 26,348 ms; Solution Agent/Ollama: 53,011 ms |
| Ticket B #10, exact repeat of Ticket A | Reused the approved Ticket A memory from Meko; verified; status `open` | 21,107 ms | Memory retrieval stage: 21,106 ms; Solution Agent reused memory without generation |

Ticket B's selected Meko record ID was `d1a250ae-5f1b-4214-8ece-537a40167e8a`; Meko `raw_similarity_score` was **0.8337539661**. The app returned `memory_source=meko_memory` and `local_fallback_used=false`. Its Meko result carried MEMORA approval metadata and category `Software Issue`; no PostgreSQL memory was selected.

The Ticket A outbox row reached `succeeded` after 2 attempts, recorded the same Meko ID, and had `shared=false`. The datapack reported 2 private memories, 0 collective/shared memories, and 0 Knowledge Base files after the controlled test. Promotion remained disabled.

## Search-shape investigation and bounded probes

The live Meko result contract differed from the client's original parser assumptions:

- `memory_search` rows place stored content in `memory` (not only `text`/`content`).
- `context_search` places each source list under `results.memory` (with sibling `knowledge_base` and `conversation` buckets).
- Meko `memory_add.run_id` is trace metadata, not a persisted source filter; the durable source key is present in the approved memory text/metadata.

The parser now accepts those response shapes. Meko ticket queries now use `Title`, `Category`, and `Problem` labels to align with the stored text format. The existing relevance/verification thresholds were not lowered.

Three read-only probes against the earlier private synthetic memory took about **30.28 seconds total**. The source-marker query and two natural-language/paraphrase queries scored **0.5026**, **0.5863**, and **0.5824**, all below the configured `0.75` retrieval threshold and therefore not eligible for automatic reuse. A structured application-shaped probe against that record returned **0.7511**. The actual Ticket B result returned **0.8338** and passed both retrieval and verification gates.

## Limits

- One A/B pair cannot establish a general latency improvement, precision/recall, or production performance. Ticket B is an exact repeat, not a broad paraphrase test.
- Timings include network/service conditions and local inference hardware; there is one observation per workflow case.
- The 36-ticket live benchmark was not run. Its earlier unbounded attempt produced no report and was stopped. Dataset validation remains separate and offline.
- The approved learning remains private because promotion is intentionally disabled; this does not verify visibility to other datapack members.

## Challenge 2 measurement scope

The live pair measured 79,359 ms and 21,107 ms. Its observed time reduction is approximately 73.4% for this pair only. No population estimate, token count, human approval rate or shared visibility rate can be inferred from these two observations. The 36-ticket corpus is available for a separate authorized benchmark. Hardware specifications were not recorded in this report.
