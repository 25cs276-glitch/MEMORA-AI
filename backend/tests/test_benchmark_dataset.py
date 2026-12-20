import json
from pathlib import Path


def test_benchmark_dataset_is_synthetic_and_has_required_coverage():
    root = Path(__file__).resolve().parents[2]
    dataset = json.loads((root / "dataset" / "it_helpdesk_eval.json").read_text(encoding="utf-8"))
    tickets = dataset["evaluation_tickets"]
    assert dataset["metadata"]["synthetic_only"] is True
    assert len(tickets) >= 30
    assert len(dataset["verified_memories"]) >= 10
    categories = {item["expected_category"] for item in tickets}
    assert {
        "Account Access", "Website Performance", "Network Issue",
        "Hardware Issue", "Software Issue",
    }.issubset(categories)
    assert {"first_time", "repeat", "false_match"}.issubset(
        {item["case_type"] for item in tickets}
    )
    assert all("@" not in item["description"] for item in tickets)


def test_every_repeat_ticket_has_a_reference_key():
    root = Path(__file__).resolve().parents[2]
    dataset = json.loads((root / "dataset" / "it_helpdesk_eval.json").read_text(encoding="utf-8"))
    repeats = [item for item in dataset["evaluation_tickets"] if item["case_type"] == "repeat"]
    assert repeats
    assert all(item["expected_memory_key"] for item in repeats)
