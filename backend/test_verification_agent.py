
from agents.verification_agent import VerificationAgent

agent = VerificationAgent()


# TEST 1: Relevant verified memory
print("\n========== TEST 1 ==========")

solution1 = {
    "solution": "Clear browser cache and cookies.",
    "source": "Collective Memory",
    "memory_used": True,
    "requires_investigation": False,
    "generated": True
}

result1 = agent.verify_solution(
    solution_result=solution1,
    similarity_score=0.9421
)

print(result1)


# TEST 2: No relevant memory
print("\n========== TEST 2 ==========")

solution2 = {
    "solution": "Human investigation required.",
    "source": "Human Investigation",
    "memory_used": False,
    "requires_investigation": True,
    "generated": True
}

result2 = agent.verify_solution(
    solution_result=solution2,
    similarity_score=None
)

print(result2)


# TEST 3: Low similarity
print("\n========== TEST 3 ==========")

result3 = agent.verify_solution(
    solution_result=solution1,
    similarity_score=0.52
)

print(result3)


print("\nVerification Agent testing completed!")
