"""Opt-in live Meko benchmark. Never runs during test collection.

Reference memories and tickets are synthetic and come from dataset/it_helpdesk_eval.json.
The default mode performs read-only searches. Seeding requires BOTH --seed-reference-memories
and --allow-datapack-writes; it never promotes benchmark memories into shared knowledge.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
import sys
import time

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
load_dotenv(BACKEND / ".env")

from agents.solution_agent import SolutionAgent  # noqa: E402
from agents.ticket_analysis_agent import TicketAnalysisAgent  # noqa: E402
from agents.verification_agent import VerificationAgent  # noqa: E402
from integrations.meko_client import (  # noqa: E402
    MekoMCPClient,
    MekoUnavailable,
    extract_conversation_id,
    extract_search_hits,
)


def percentile_summary(samples: list[float]) -> dict:
    if not samples:
        return {"sample_count": 0, "average_ms": None, "median_ms": None}
    return {
        "sample_count": len(samples),
        "average_ms": round(statistics.mean(samples), 2),
        "median_ms": round(statistics.median(samples), 2),
    }


def seed_reference_memories(client: MekoMCPClient, memories: list[dict]) -> dict:
    """Explicitly add synthetic private benchmark memories, never promote them."""
    added = skipped = failed = 0
    for memory in memories:
        key = f"MEMORA-BENCH-MEMORY-{int(memory['id']):02d}"
        try:
            before = client.memory_search(key, limit=10)
            found = any(
                key in str(hit.get("metadata", {})) or key in str(hit.get("solution", ""))
                for hit in extract_search_hits(before, "memory")
            )
            if found:
                skipped += 1
                continue
            text = (
                f"MEMORA_BENCHMARK_KEY: {key}\n"
                f"Title: {memory['title']}\nCategory: {memory['category']}\n"
                f"Problem: {memory['problem_pattern']}\nApproved solution: {memory['solution']}"
            )
            conversation = client.create_conversation(
                f"memora-benchmark-{key}",
                f"MEMORA benchmark memory {int(memory['id']):02d}",
                metadata={"source": "MEMORA-BENCHMARK", "benchmark_memory_key": key},
                agent_id="memora-ai-benchmark",
            )
            conversation_id = extract_conversation_id(conversation)
            if not conversation_id:
                raise MekoUnavailable(
                    "Meko benchmark conversation creation did not return a UUID."
                )
            client.call("memory_add", {
                "text": text,
                "datapack_id": client.settings.datapack_id,
                "agent_id": "memora-ai-benchmark",
                "conversation_id": conversation_id,
                "run_id": key,
                "metadata": json.dumps({
                    "source": "MEMORA-BENCHMARK",
                    "benchmark_memory_key": key,
                    "synthetic": True,
                    "category": memory["category"],
                    "title": memory["title"],
                    "problem_pattern": memory["problem_pattern"],
                    "solution": memory["solution"],
                }, separators=(",", ":")),
            })
            added += 1
        except Exception:
            failed += 1
    return {"added": added, "already_present": skipped, "failed": failed,
            "sharing": "private only; this script never calls memory_promote"}


def run_live_benchmark(*, seed: bool = False, allow_writes: bool = False) -> dict:
    data = json.loads((ROOT / "dataset" / "it_helpdesk_eval.json").read_text(encoding="utf-8"))
    client = MekoMCPClient()
    if not client.settings.configured:
        raise RuntimeError("Live Meko benchmark requires MEKO_ENABLED=true and MEKO_API_KEY in protected backend configuration.")
    if seed and not allow_writes:
        raise RuntimeError("Seeding writes to the existing datapack; pass --allow-datapack-writes explicitly.")

    seed_result = seed_reference_memories(client, data["verified_memories"]) if seed else None
    analyzer, solver, verifier = TicketAnalysisAgent(), SolutionAgent(), VerificationAgent()
    seen = 0
    context_calls = kb_calls = kb_hits = meko_hits = correct_reuses = wrong_matches = 0
    generation_times: list[float] = []
    pipeline_times: list[float] = []
    repeat_pipeline: list[float] = []
    first_pipeline: list[float] = []
    human_reviews = approvals = rejections = 0
    ticket_results = []
    expected_positive = false_positive = false_negative = true_negative = 0

    for ticket in data["evaluation_tickets"]:
        start = time.perf_counter()
        analysis = analyzer.analyze_ticket(
            title=ticket["title"], description=ticket["description"],
            provided_category=ticket["provided_category"],
        )
        query = f"{ticket['title']}. {ticket['description']}"
        context_calls += 1
        context = client.context_search(query, limit=5)
        hits = extract_search_hits(context, "memory")
        if not hits:
            hits = extract_search_hits(client.memory_search(query, limit=10), "memory")

        kb_calls += 1
        kb = client.knowledgebase_search(query, limit=3)
        docs = extract_search_hits(kb, "knowledge_base")
        kb_hits += len(docs)

        benchmark_hits = []
        for hit in hits:
            metadata = hit.get("metadata") or {}
            if metadata.get("source") == "MEMORA-BENCHMARK":
                benchmark_hits.append(hit)
        expected_key = ticket.get("expected_memory_key")
        matching = [h for h in benchmark_hits if (h.get("metadata") or {}).get("benchmark_memory_key") == expected_key]
        # Meko returns results in its composite relevance order; the `score`
        # field is not calibrated cosine similarity.
        predicted = benchmark_hits[0] if benchmark_hits else None
        predicted_key = (predicted or {}).get("metadata", {}).get("benchmark_memory_key")
        if predicted:
            meko_hits += 1
            if expected_key:
                expected_positive += 1
                if predicted_key == expected_key:
                    correct_reuses += 1
                else:
                    false_positive += 1
                    wrong_matches += 1
                    false_negative += 1
            else:
                false_positive += 1
                wrong_matches += 1
        elif expected_key:
            expected_positive += 1
            false_negative += 1
        else:
            true_negative += 1

        reused = bool(expected_key and predicted_key == expected_key and matching)
        generation_ms = None
        if reused:
            solution_result = {
                "solution": matching[0].get("solution") or "",
                "source": "Meko Memory", "memory_used": True,
                "generation_method": "meko_memory",
            }
        else:
            generation_start = time.perf_counter()
            solution_result = solver.generate_solution(
                title=ticket["title"], description=ticket["description"],
                category=analysis["category"],
            )
            generation_ms = (time.perf_counter() - generation_start) * 1000
            generation_times.append(generation_ms)

        verified = verifier.verify_solution(
            solution_result=solution_result,
            similarity_score=(0.9 if reused else 0.0),
        )
        human = verified.get("decision") == "needs_human_review" or not verified.get("verified")
        human_reviews += int(human)
        elapsed_ms = (time.perf_counter() - start) * 1000
        pipeline_times.append(elapsed_ms)
        (repeat_pipeline if ticket.get("case_type") == "repeat" else first_pipeline).append(elapsed_ms)
        ticket_results.append({
            "ticket_id": ticket["id"], "case_type": ticket.get("case_type"),
            "expected_memory_key": expected_key,
            "matched_memory_key": predicted_key,
            "reused": reused, "retrieval_candidates": len(benchmark_hits),
            "knowledgebase_hit_count": len(docs), "generation_ms": round(generation_ms, 2) if generation_ms is not None else None,
            "pipeline_ms": round(elapsed_ms, 2), "human_review_required": human,
            "solution_source": solution_result.get("source"),
        })
        seen += 1

    precision = correct_reuses / max(correct_reuses + wrong_matches, 1)
    recall = correct_reuses / max(expected_positive, 1)
    first_avg = statistics.mean(first_pipeline) if first_pipeline else None
    repeat_avg = statistics.mean(repeat_pipeline) if repeat_pipeline else None
    improvement = (
        round((first_avg - repeat_avg) / first_avg * 100, 2)
        if first_avg and repeat_avg is not None else None
    )
    return {
        "mode": "live_meko_read_only" if not seed else "live_meko_with_synthetic_seed_writes",
        "datapack_id": client.settings.datapack_id,
        "dataset_size": {"tickets": seen, "synthetic_reference_memories": len(data["verified_memories"])},
        "seed_result": seed_result,
        "metrics": {
            "context_search_calls": context_calls, "knowledgebase_search_calls": kb_calls,
            "knowledgebase_hits": kb_hits, "meko_retrieval_hits": meko_hits,
            "successful_reuse": correct_reuses, "false_matches": wrong_matches,
            "true_negatives": true_negative, "false_negatives": false_negative,
            "retrieval_precision": round(precision, 4), "retrieval_recall": round(recall, 4),
            "solution_generation_latency": percentile_summary(generation_times),
            "pipeline_latency": percentile_summary(pipeline_times),
            "first_time_pipeline_latency": percentile_summary(first_pipeline),
            "repeat_pipeline_latency": percentile_summary(repeat_pipeline),
            "repeat_pipeline_latency_reduction_percent": improvement,
            "human_reviews_required": human_reviews,
            "approvals": "not measured: read-only benchmark does not submit reviews",
            "rejections": "not measured: read-only benchmark does not submit reviews",
            "agent_steps_per_ticket": 4,
            "llm_token_usage": "unavailable: current Ollama adapter does not expose token counters",
            "memory_write_success_failures_retries": "not measured by this read-only benchmark; covered by outbox tests",
        },
        "results": ticket_results,
        "limitations": [
            "Live measurements depend on datapack contents, network conditions, Meko tier and local Ollama availability.",
            "This benchmark does not approve or reject tickets or write solution memories.",
            "Reference memories are only visible to the benchmark if seeded into this Meko account/datapack.",
            "Repeat latency is measured from retrieval through the same classification/verification steps, not real-world human resolution time.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="Validate dataset shape without network calls.")
    parser.add_argument("--seed-reference-memories", action="store_true", help="Write synthetic private reference memories to the configured datapack.")
    parser.add_argument("--allow-datapack-writes", action="store_true", help="Required with --seed-reference-memories.")
    parser.add_argument("--output", default=str(ROOT / "experiments" / "meko_benchmark_report.json"))
    args = parser.parse_args()
    data = json.loads((ROOT / "dataset" / "it_helpdesk_eval.json").read_text(encoding="utf-8"))
    if args.validate_only:
        if len(data.get("evaluation_tickets", [])) < 30:
            raise SystemExit("Dataset must contain at least 30 tickets.")
        print(f"Dataset valid: {len(data['evaluation_tickets'])} synthetic tickets; no network or database access.")
        return
    report = run_live_benchmark(
        seed=args.seed_reference_memories,
        allow_writes=args.allow_datapack_writes,
    )
    output = Path(args.output)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "metrics": report["metrics"]}, indent=2))


if __name__ == "__main__":
    main()
