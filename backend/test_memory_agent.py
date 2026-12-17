
from database import SessionLocal
from main import generate_embedding, calculate_similarity
from agents.memory_retrieval_agent import MemoryRetrievalAgent


# Initialize Memory Retrieval Agent
agent = MemoryRetrievalAgent(
    generate_embedding=generate_embedding,
    calculate_similarity=calculate_similarity,
    threshold=0.45
)


# Connect to PostgreSQL
db = SessionLocal()

try:
    # Test with a login problem
    ticket_text = (
        "I reset my password but I cannot log in to my account."
    )

    result = agent.retrieve_memory(
        ticket_text=ticket_text,
        db=db
    )

    print("\nMEMORY RETRIEVAL TEST")
    print("--------------------")

    if result["memory"]:
        print("Memory found:", result["memory"].title)
        print("Suggested solution:", result["memory"].solution)
        print("Similarity score:", result["similarity_score"])
    else:
        print("No matching memory found.")

finally:
    db.close()
