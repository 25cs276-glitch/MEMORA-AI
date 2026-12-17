
from database import SessionLocal
from models import CollectiveMemory
from sentence_transformers import SentenceTransformer
import numpy as np

print("Loading embedding model...")

model = SentenceTransformer("all-MiniLM-L6-v2")


def generate_embedding(text):
    return model.encode(
        text,
        normalize_embeddings=True
    )


def calculate_similarity(vector1, vector2):
    return float(np.dot(vector1, vector2))


test_tickets = [
    {
        "name": "Laptop overheating",
        "text": (
            "Laptop fan runs loudly and system heats up. "
            "The laptop becomes very hot during simple tasks."
        )
    },
    {
        "name": "Battery problem",
        "text": (
            "My laptop battery drains quickly and "
            "does not hold charge."
        )
    },
    {
        "name": "Account login problem",
        "text": (
            "I cannot log into my account. "
            "My password is not accepted."
        )
    },
    {
        "name": "Printer problem",
        "text": (
            "My printer is not printing documents "
            "and paper gets stuck inside."
        )
    }
]

db = SessionLocal()

try:
    memories = db.query(CollectiveMemory).filter(
        CollectiveMemory.verified == True
    ).all()

    print(f"\nVerified memories found: {len(memories)}")

    for test in test_tickets:

        ticket_embedding = generate_embedding(test["text"])

        scores = []

        for memory in memories:

            memory_embedding = memory.embedding

            if memory_embedding is None:
                memory_text = (
                    f"{memory.title}. {memory.problem_pattern}"
                )
                memory_embedding = generate_embedding(memory_text)
            else:
                memory_embedding = np.array(memory_embedding)

            score = calculate_similarity(
                ticket_embedding,
                memory_embedding
            )

            scores.append((score, memory.title))

        scores.sort(reverse=True)

        print("\n" + "=" * 55)
        print(f"TEST: {test['name']}")
        print("-" * 55)

        for score, title in scores[:5]:
            print(f"{score:.4f} | {title}")

finally:
    db.close()
