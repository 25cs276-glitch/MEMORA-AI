"""Read-only Meko Ticket B retrieval verification for a previously approved Ticket A.

This script talks only to Meko MCP. It does not connect to PostgreSQL and
does not modify memora_ai. It never prints the API key.

Pass the source key recorded for a human-approved Ticket A outbox entry.
Success requires Meko to return that memory for Ticket B as a verified hit.
PostgreSQL fallback is not used here, so a pass is a true Meko retrieval.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")

from integrations.meko_client import (  # noqa: E402
    MekoMCPClient,
    extract_search_hits,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-key", required=True, help="Source key from the approved Meko outbox entry")
    parser.add_argument(
        "--ticket-b-query",
        default="My laptop keeps losing its wireless network connection.",
    )
    args = parser.parse_args()
    client = MekoMCPClient()
    public = client.settings.public_status()
    report = {
        "test": "live_meko_ticket_a_to_ticket_b",
        "configured": public.get("configured"),
        "reason": public.get("reason"),
        "datapack_id": public.get("datapack_id"),
        "passed": False,
        "meko_memory_id": None,
        "retrieval_source": None,
        "similarity_score": None,
        "similarity_score_kind": None,
        "reused": False,
        "notes": [],
    }
    if not client.settings.configured:
        report["notes"].append(
            "Meko is not configured. Set MEKO_ENABLED=true and MEKO_API_KEY in "
            "ignored backend/.env, then rerun this script."
        )
        print(json.dumps({k: v for k, v in report.items() if k != "notes"} | {
            "blocker": report["notes"][0]
        }, indent=2))
        return 2

    start = time.perf_counter()
    try:
        tools = {tool["name"] for tool in client.discover_tools()}
        report["available_tools"] = sorted(tools)
        prior = client.memory_search(args.source_key, limit=10)
        hits = extract_search_hits(prior, "memory")
        existing = next(
            (
                hit for hit in hits
                if hit.get("verified")
                and (
                    hit.get("source_key") == args.source_key
                    or args.source_key in str(hit)
                )
            ),
            None,
        )
        if not existing:
            report["notes"].append(
                "No verified Meko memory matching this approved source key was found; "
                "this read-only probe did not call memory_add."
            )
            report["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)
            print(json.dumps(report, indent=2))
            return 1
        report["meko_memory_id"] = existing.get("id")

        context = client.context_search(args.ticket_b_query, limit=5)
        context_hits = extract_search_hits(context, "memory")
        report["context_search_candidates"] = len(context_hits)
        match = next(
            (
                hit for hit in context_hits
                if hit.get("verified") and (
                    hit.get("source_key") == args.source_key
                    or args.source_key in str(hit.get("solution") or "")
                    or args.source_key in str(hit.get("metadata") or "")
                )
            ),
            None,
        )
        if match is None:
            direct = client.memory_search(args.ticket_b_query, limit=10)
            direct_hits = extract_search_hits(direct, "memory")
            report["memory_search_candidates"] = len(direct_hits)
            match = next(
                (
                    hit for hit in direct_hits
                    if hit.get("verified") and (
                        hit.get("source_key") == args.source_key
                        or args.source_key in str(hit.get("solution") or "")
                        or args.source_key in str(hit.get("metadata") or "")
                    )
                ),
                None,
            )
            report["retrieval_source"] = "meko_memory_search" if match else None
        else:
            report["retrieval_source"] = "meko_context_search"

        if match:
            report["similarity_score"] = match.get("score")
            report["similarity_score_kind"] = match.get("score_kind")
            report["reused"] = bool(
                match.get("verified")
                and match.get("source_key") == args.source_key
                and match.get("solution")
            )
            report["passed"] = bool(match.get("verified") and report["reused"])
            if not report["passed"]:
                report["notes"].append(
                    "A Meko hit was returned but MEMORA could not confirm the Ticket A solution text."
                )
        else:
            report["notes"].append(
                "Meko did not return the verified Ticket A source key for Ticket B. "
                "This probe did not use PostgreSQL fallback or write a memory."
            )
    except Exception as exc:
        report["notes"].append(f"Live Meko call failed ({type(exc).__name__}).")
        report["error_type"] = type(exc).__name__
    report["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)

    printable = {k: v for k, v in report.items() if k not in {"notes"}}
    printable["note_count"] = len(report["notes"])
    printable["first_note"] = report["notes"][0] if report["notes"] else None
    print(json.dumps(printable, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
