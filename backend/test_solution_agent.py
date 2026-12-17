
from agents.solution_agent import SolutionAgent


# Initialize Solution Agent
agent = SolutionAgent()


# TEST 1: Memory is available
class MockMemory:
    solution = (
        "Clear browser cache and cookies, "
        "then request a fresh password reset link."
    )


print("\n========== TEST 1 ==========")

result1 = agent.generate_solution(
    title="Unable to login",
    description="Cannot sign in after resetting password",
    category="Account Access",
    retrieved_memory=MockMemory()
)

print("Solution:", result1["solution"])
print("Source:", result1["source"])
print("Memory used:", result1["memory_used"])
print("Investigation required:", result1["requires_investigation"])


# TEST 2: No memory is available
print("\n========== TEST 2 ==========")

result2 = agent.generate_solution(
    title="Internet connection failure",
    description="Wi-Fi disconnects frequently",
    category="Network Issue",
    retrieved_memory=None
)

print("Solution:", result2["solution"])
print("Source:", result2["source"])
print("Memory used:", result2["memory_used"])
print("Investigation required:", result2["requires_investigation"])


print("\nSolution Agent testing completed!")
