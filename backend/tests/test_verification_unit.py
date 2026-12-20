from agents.verification_agent import VerificationAgent


def test_relevant_verified_memory_passes():
    agent = VerificationAgent()
    res = agent.verify_solution(
        solution_result={"solution": "Clear browser cache.", "memory_used": True},
        similarity_score=0.86,
    )
    assert res["verified"] is True
    assert res["decision"] == "recommend_solution"
    assert res["confidence"] == 86.0


def test_meko_approved_memory_without_cosine_is_reusable():
    agent = VerificationAgent()
    res = agent.verify_solution(
        solution_result={
            "solution": "Forget the network and reconnect.",
            "memory_used": True,
            "source": "Meko Memory",
        },
        similarity_score=None,
    )
    assert res["verified"] is True
    assert res["decision"] == "recommend_solution"
    assert res["similarity_score"] is None


def test_low_similarity_requires_human_review():
    agent = VerificationAgent()
    res = agent.verify_solution(
        solution_result={"solution": "Clear browser cache.", "memory_used": True},
        similarity_score=0.76,
    )
    assert res["verified"] is False
    assert res["decision"] == "needs_human_review"


def test_ollama_generated_solution_never_auto_verified():
    agent = VerificationAgent()
    res = agent.verify_solution(
        solution_result={
            "solution": "1. Step one.\n2. Escalate to IT.",
            "memory_used": False,
            "generation_method": "ollama",
        },
        similarity_score=0.99,
    )
    assert res["verified"] is False
    assert res["decision"] == "needs_human_review"


def test_empty_or_invalid_solution_rejected():
    agent = VerificationAgent()
    assert agent.verify_solution({"solution": "   ", "memory_used": True}, 0.95)["verified"] is False
    assert agent.verify_solution(None, 0.95)["verified"] is False


def test_invalid_similarity_score_handled():
    agent = VerificationAgent()
    for bad_score in (float("nan"), -0.2, 1.5, True, "bad"):
        res = agent.verify_solution(
            solution_result={"solution": "Valid text", "memory_used": True},
            similarity_score=bad_score,
        )
        assert res["verified"] is False
        assert res["decision"] == "needs_human_review"
