
from database import SessionLocal
from sentence_transformers import SentenceTransformer
from agents.memory_retrieval_agent import MemoryRetrievalAgent

import numpy as np


# STEP 1: Load embedding model
print("\nLoading embedding model...")

model = SentenceTransformer("all-MiniLM-L6-v2")


# STEP 2: Generate embeddings
def generate_embedding(text):

    embedding = model.encode(
        text,
        normalize_embeddings=True
    )

    return embedding.tolist()


# STEP 3: Calculate cosine similarity
def calculate_similarity(vector1, vector2):

    return float(np.dot(vector1, vector2))


# STEP 4: Initialize Memory Retrieval Agent
agent = MemoryRetrievalAgent(
    generate_embedding=generate_embedding,
    calculate_similarity=calculate_similarity,
    threshold=0.75
)


# STEP 5: Define test cases
test_cases = [

    {
        "name": "Laptop overheating - Ticket 64",
        "ticket": (
            "Laptop fan runs loudly and system heats up. "
            "My laptop becomes very hot during simple tasks. "
            "The fan makes continuous noise, and the system "
            "becomes slow even when I am not running heavy "
            "applications."
        ),
        "expected": True
    },

    {
        "name": "Battery problem",
        "ticket": (
            "My laptop battery drains quickly and "
            "does not hold charge."
        ),
        "expected": True
    },

    {
        "name": "Account login problem",
        "ticket": (
            "I cannot log into my account. "
            "My password is not accepted."
        ),
        "expected": True
    },

    {
        "name": "Printer problem",
        "ticket": (
            "My printer is not printing documents "
            "and paper gets stuck inside."
        ),
        "expected": False
    }

]


# STEP 6: Execute tests
db = SessionLocal()

passed = 0
failed = 0

try:

    print("\nMEMORA AI - MEMORY RETRIEVAL TESTS")
    print("=" * 55)

    for index, test in enumerate(test_cases, start=1):

        print(f"\nTest {index}: {test['name']}")
        print("-" * 55)

        result = agent.retrieve_memory(
            ticket_text=test["ticket"],
            db=db
        )

        actual = result["memory_found"]
        similarity = result["similarity_score"]

        print(f"Similarity Score: {similarity:.4f}")

        if result["memory"] is not None:

            print(
                "Matched Memory: "
                f"{result['memory'].title}"
            )

        else:

            print("Matched Memory: None")

        print(f"Expected Memory Found: {test['expected']}")
        print(f"Actual Memory Found: {actual}")

        if actual == test["expected"]:

            print("RESULT: PASS")
            passed += 1

        else:

            print("RESULT: FAIL")
            failed += 1

    # STEP 7: Final summary
    print("\n" + "=" * 55)
    print("MEMORY RETRIEVAL TEST SUMMARY")
    print("=" * 55)

    print(f"Passed: {passed}")
    print(f"Failed: {failed}")
    print(f"Total: {len(test_cases)}")

    accuracy = (passed / len(test_cases)) * 100

    print(f"Test Pass Rate: {accuracy:.2f}%")

    if failed == 0:
        print("\nALL TESTS PASSED SUCCESSFULLY!")

    else:
        print("\nSOME TESTS FAILED. INVESTIGATION REQUIRED.")

finally:

    db.close()
