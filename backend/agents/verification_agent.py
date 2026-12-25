import math


class VerificationAgent:
    """Validates solution provenance and similarity before recommending without review."""

    def verify_solution(
        self,
        solution_result: dict,
        similarity_score: float = None,
        threshold: float = 0.78,
    ):
        # Step 1: Check whether a non-empty solution exists
        if (
            not isinstance(solution_result, dict)
            or not isinstance(solution_result.get("solution"), str)
            or not solution_result.get("solution").strip()
        ):
            return {
                "verified": False,
                "confidence": 0,
                "similarity_score": 0.0,
                "decision": "needs_human_review",
                "reason": "No valid solution available.",
            }

        # Step 2: Validate similarity score
        try:
            if isinstance(similarity_score, bool):
                raise ValueError("Invalid similarity score")

            score = float(similarity_score if similarity_score is not None else 0.0)
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise ValueError("Similarity must be between 0 and 1")
        except (ValueError, TypeError):
            score = 0.0

        # Step 3: Validate threshold
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, (int, float))
            or not math.isfinite(threshold)
            or not 0 <= threshold <= 1
        ):
            threshold = 0.78

        memory_used = solution_result.get("memory_used", False)
        validation = solution_result.get("validation")
        if isinstance(validation, dict) and validation.get("valid") is False:
            return {
                "verified": False,
                "confidence": 0,
                "similarity_score": round(score * 100, 2),
                "decision": "needs_human_review",
                "reason": "Solution failed automated validation checks. Human review is required.",
            }

        meko_sources = {"Meko Memory", "Meko Shared Knowledge"}
        source = solution_result.get("source")

        # Step 4: Only relevant verified collective memory can pass automatic verification
        if memory_used is True and solution_result.get("requires_investigation") is not True:
            if score >= threshold:
                return {
                    "verified": True,
                    "confidence": round(score * 100, 2),
                    "similarity_score": round(score * 100, 2),
                    "decision": "recommend_solution",
                    "reason": "Solution retrieved from relevant verified collective memory.",
                }
            if source in meko_sources and similarity_score is None:
                return {
                    "verified": True,
                    "confidence": 90,
                    "similarity_score": None,
                    "decision": "recommend_solution",
                    "reason": (
                        "Solution retrieved from a human-approved MEMORA memory in Meko. "
                        "Meko did not supply a cosine similarity score; reuse is authorized "
                        "by MEMORA approval metadata, not an estimated similarity."
                    ),
                }
            if solution_result.get("exact_match") is True and similarity_score is None:
                return {
                    "verified": True,
                    "confidence": 95,
                    "similarity_score": None,
                    "decision": "recommend_solution",
                    "reason": (
                        "Exact repeated ticket matched a human-verified collective memory "
                        "(lexical exact match; no embedding similarity score computed)."
                    ),
                }

        # Step 5: All other solutions (low similarity, Ollama-generated, fallback) require human review
        if memory_used is True:
            reason = (
                "Retrieved memory similarity is below the verification threshold. "
                "Human review is required."
            )
        elif solution_result.get("generation_method") in (
            "ollama",
            "ollama_corrected",
            "openrouter",
            "openrouter_corrected",
            "fallback",
            "validation_failed",
            "error_fallback",
        ):
            reason = (
                "AI-generated or fallback solution requires human review before approval."
            )
        else:
            reason = (
                "No sufficiently relevant verified memory was found. "
                "Human investigation is required."
            )

        return {
            "verified": False,
            "confidence": 0,
            "similarity_score": round(score * 100, 2),
            "decision": "needs_human_review",
            "reason": reason,
        }
