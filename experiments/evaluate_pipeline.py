import json
from pathlib import Path
import sys
import time

import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from agents.memory_retrieval_agent import MemoryRetrievalAgent  # noqa: E402
from agents.ticket_analysis_agent import TicketAnalysisAgent  # noqa: E402
from agents.verification_agent import VerificationAgent  # noqa: E402
from database import Base  # noqa: E402
from embeddings import load_model  # noqa: E402
from models import CollectiveMemory  # noqa: E402


def run_evaluation():
    dataset_path = ROOT / "dataset" / "it_helpdesk_eval.json"
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))

    print("Loading FastEmbed sentence-transformers/all-MiniLM-L6-v2...")
    model = load_model("sentence-transformers/all-MiniLM-L6-v2", local_only=False)

    def generate_embedding(text: str):
        return model.encode(
            MemoryRetrievalAgent.normalize_text(text),
            normalize_embeddings=True,
        ).tolist()

    def calculate_similarity(v1, v2):
        a = np.array(v1, dtype=np.float32)
        b = np.array(v2, dtype=np.float32)
        return float(np.dot(a, b))

    # Isolated in-memory SQLite DB so production PostgreSQL is untouched
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()

    try:
        for mem in dataset["verified_memories"]:
            text = f"{mem['title']}. {mem['problem_pattern']}"
            db.add(
                CollectiveMemory(
                    id=mem["id"],
                    title=mem["title"],
                    problem_pattern=mem["problem_pattern"],
                    category=mem["category"],
                    solution=mem["solution"],
                    confidence=92,
                    verified=True,
                    embedding=generate_embedding(text),
                )
            )
        db.commit()

        analyzer = TicketAnalysisAgent()
        retriever = MemoryRetrievalAgent(
            generate_embedding=generate_embedding,
            calculate_similarity=calculate_similarity,
            threshold=0.75,
        )
        verifier = VerificationAgent()

        tp = fp = tn = fn = 0
        exact_match_hits = 0
        expected_positives = 0
        cat_correct = 0
        timings_ms = []
        per_ticket = []

        for ticket in dataset["evaluation_tickets"]:
            start = time.perf_counter()
            analysis = analyzer.analyze_ticket(
                title=ticket["title"],
                description=ticket["description"],
                provided_category=ticket["provided_category"],
            )
            retrieval = retriever.retrieve_memory(
                ticket_text=f"{ticket['title']}. {ticket['description']}",
                db=db,
                category=analysis["category"],
            )
            verification = verifier.verify_solution(
                solution_result={
                    "solution": retrieval["memory"].solution if retrieval["memory"] else "Human investigation",
                    "memory_used": retrieval["memory_found"],
                },
                similarity_score=retrieval["similarity_score"],
            )
            elapsed_ms = (time.perf_counter() - start) * 1000
            timings_ms.append(elapsed_ms)

            if analysis["category"] == ticket["expected_category"]:
                cat_correct += 1

            expected_id = ticket["expected_memory_id"]
            predicted_id = retrieval["memory"].id if retrieval["memory"] else None

            if expected_id is not None:
                expected_positives += 1
                if predicted_id == expected_id:
                    tp += 1
                    exact_match_hits += 1
                elif predicted_id is not None:
                    fp += 1  # wrong memory retrieved
                else:
                    fn += 1
            else:
                if predicted_id is not None:
                    fp += 1
                else:
                    tn += 1

            per_ticket.append(
                {
                    "id": ticket["id"],
                    "title": ticket["title"],
                    "expected_category": ticket["expected_category"],
                    "predicted_category": analysis["category"],
                    "expected_memory_id": expected_id,
                    "predicted_memory_id": predicted_id,
                    "similarity_score": retrieval["similarity_score"],
                    "verified_recommendation": verification["verified"],
                    "processing_ms": round(elapsed_ms, 2),
                }
            )

        total = len(dataset["evaluation_tickets"])
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (
            (2 * precision * recall / (precision + recall))
            if (precision + recall) > 0
            else 0.0
        )
        retrieval_accuracy = (tp + tn) / total if total > 0 else 0.0
        fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
        category_accuracy = cat_correct / total if total > 0 else 0.0
        avg_ms = sum(timings_ms) / len(timings_ms) if timings_ms else 0.0

        report = {
            "dataset_metadata": dataset["metadata"],
            "dataset_size": {
                "verified_memories": len(dataset["verified_memories"]),
                "evaluation_tickets": total,
                "expected_matches": expected_positives,
                "expected_novels": total - expected_positives,
            },
            "metrics": {
                "true_positives": tp,
                "false_positives": fp,
                "true_negatives": tn,
                "false_negatives": fn,
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1_score": round(f1, 4),
                "retrieval_accuracy": round(retrieval_accuracy, 4),
                "false_positive_rate": round(fpr, 4),
                "category_classification_accuracy": round(category_accuracy, 4),
                "average_processing_time_ms": round(avg_ms, 2),
            },
            "results": per_ticket,
        }

        out_path = ROOT / "experiments" / "evaluation_report.json"
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

        print("\n=== MEMORA AI BENCHMARK RESULTS ===")
        for k, v in report["metrics"].items():
            print(f"{k}: {v}")
        print(f"\nReport written to: {out_path}")
    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    run_evaluation()
