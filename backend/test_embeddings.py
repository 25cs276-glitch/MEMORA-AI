from sentence_transformers import SentenceTransformer

# Load the AI model
model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")

# Sample problems
problems = [
    "I cannot log in after resetting my password",
    "My password reset is not allowing me to access my account",
    "My printer is not connecting to my laptop"
]

# Generate embeddings
embeddings = model.encode(problems)

print("Embeddings generated successfully!")
print("Number of problems:", len(embeddings))
print("Embedding dimensions:", embeddings.shape)