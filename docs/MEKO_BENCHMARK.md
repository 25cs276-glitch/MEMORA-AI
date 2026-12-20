# Meko Benchmark Method and Current Evidence

## Synthetic test corpus

`dataset/it_helpdesk_eval.json` contains 10 synthetic reference memories and 36 synthetic support tickets across Account Access, Website Performance, Network Issue, Hardware Issue and Software Issue. Ticket labels distinguish `first_time`, `repeat` and `false_match`. False-match cases deliberately share wording while having a different underlying cause. Each repeat ticket points to a stable `MEMORA-BENCH-MEMORY-NN` key.

Validate the dataset without network or database access:

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest -q tests\test_benchmark_dataset.py
cd ..
.\backend\venv\Scripts\python.exe .\experiments\benchmark_meko.py --validate-only
```

## Live Meko benchmark

The benchmark script is opt-in. It calls Meko `context_search` for each ticket, confirms an empty memory bucket with `memory_search`, searches the Knowledge Base, classifies each ticket, generates solutions through the existing Ollama Solution Agent when no expected Meko reference is found, and measures Verification Agent and end-to-end pipeline timing. It records the returned Meko match key and evaluates against each ticket's expected key.

Before running, configure the protected Meko key and `MEKO_ENABLED=true`. If the benchmark memories are not already in the datapack, the explicit seed command writes ten synthetic memories into the existing datapack's private memory space. It never promotes them or deletes them:

```powershell
.\backend\venv\Scripts\python.exe .\experiments\benchmark_meko.py --seed-reference-memories --allow-datapack-writes
```

Then rerun without seeding for a read-only measurement:

```powershell
.\backend\venv\Scripts\python.exe .\experiments\benchmark_meko.py
```

The generated report is `experiments/meko_benchmark_report.json` (ignored by Git). It includes sample count, average and median for Meko generation and full pipeline latency, retrieval precision/recall, false matches, first-time versus repeat latency, Knowledge Base hits and human-review requirement counts. Repeat latency reduction is calculated as `(first-time average - repeat average) / first-time average`. This is an in-process synthetic comparison, not a measured improvement in real human resolution time.

The script does not approve/reject tickets or write approved solution memories. Approval-write success/failure/retry metrics are measured by the integration outbox and are not reported by the read-only ticket benchmark. Token usage is unavailable because the current Ollama adapter does not expose token counts. Meko request latency includes network and server time; local generation time includes Ollama generation/validation and may perform a correction request.

## Verified results and limitations

The existing `experiments/evaluation_report.json` contains a previous **PostgreSQL-only semantic retrieval** benchmark over 10 local synthetic memories and 24 tickets. Its recorded results were:

| Metric | Recorded value | Scope |
| --- | ---: | --- |
| Precision | 1.0000 | Local PostgreSQL memory retrieval |
| Recall | 0.9333 | 14/15 expected matches retrieved exactly |
| F1 | 0.9655 | Local retrieval |
| False-positive rate | 0.0000 | Nine expected no-match tickets |
| Category accuracy | 1.0000 | Ticket Analysis Agent on 24 examples |
| Mean processing time | 22.93 ms | Analyzer + local retrieval + verification in the prior run |

These are historical recorded measurements, not rerun in this phase and **not Meko metrics**. They do not measure Ollama latency, network transport, human review time, or Meko memory retrieval. The updated corpus contains 36 tickets, so the 24-ticket report is no longer a report over the current corpus.

The benchmark dataset has been validated: 36 synthetic tickets and 10 reference memories, with no network or database access. Live Meko tool discovery and read-only retrieval probes passed; MCP SDK 1.30.0 is installed. A bounded live Ticket A -> human approval -> outbox delivery -> Ticket B retrieval check passed. It measured one first-time and one repeat ticket, not a population benchmark; the full 36-ticket live run remains intentionally unrun. See the repository-root `BENCHMARK_REPORT.md` for the one-pair latency and retrieval evidence. No live result is inferred from the historical PostgreSQL-only report.
