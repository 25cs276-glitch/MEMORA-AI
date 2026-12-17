import math
import re
from sqlalchemy.orm import Session

from models import CollectiveMemory


class MemoryRetrievalAgent:
    """Retrieves the strongest relevant verified collective memory using cosine similarity."""

    def __init__(
        self,
        generate_embedding,
        calculate_similarity,
        threshold: float = 0.75,
    ):
        self.generate_embedding = generate_embedding
        self.calculate_similarity = calculate_similarity
        self.threshold = threshold

    @staticmethod
    def normalize_text(text: str) -> str:
        """Normalize whitespace and common IT formatting variants without losing semantics."""
        if not text:
            return ""
        cleaned = text.strip()
        cleaned = re.sub(r"\bwi[\s\-]+fi\b", "Wi-Fi", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\blog[\s\-]+in\b", "login", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bsign[\s\-]+in\b", "signin", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned)
        return cleaned

    @staticmethod
    def _is_valid_embedding(embedding) -> bool:
        """Verify an embedding is a non-empty sequence of finite numeric values."""
        if not isinstance(embedding, (list, tuple)) or len(embedding) == 0:
            return False
        try:
            return all(
                not isinstance(v, bool) and math.isfinite(float(v))
                for v in embedding
            )
        except (ValueError, TypeError):
            return False

    def retrieve_memory(
        self,
        ticket_text: str,
        db: Session,
        category: str | None = None,
    ):
        # STEP 1: Validate and normalize ticket text
        normalized_query = self.normalize_text(ticket_text)
        if not normalized_query:
            return {
                "memory": None,
                "similarity_score": 0.0,
                "memory_found": False,
                "reason": "Empty ticket description.",
                "candidates_evaluated": 0,
                "top_candidates": [],
            }

        # STEP 2: Generate ticket embedding
        ticket_embedding = self.generate_embedding(normalized_query)
        if ticket_embedding is None or not self._is_valid_embedding(ticket_embedding):
            return {
                "memory": None,
                "similarity_score": 0.0,
                "memory_found": False,
                "reason": "Unable to generate valid ticket embedding.",
                "candidates_evaluated": 0,
                "top_candidates": [],
            }

        # STEP 3: Retrieve only verified memories (never unverified ones)
        memories = (
            db.query(CollectiveMemory)
            .filter(CollectiveMemory.verified.is_(True))
            .all()
        )

        if not memories:
            return {
                "memory": None,
                "similarity_score": 0.0,
                "memory_found": False,
                "reason": "No verified collective memories available.",
                "candidates_evaluated": 0,
                "top_candidates": [],
            }

        candidates = []
        embedding_updated = False
        normalized_category = (category or "").strip().lower()

        # STEP 4: Compare ticket with verified memories
        for memory in memories:
            memory_embedding = memory.embedding

            # Generate embedding if missing or invalid
            if not self._is_valid_embedding(memory_embedding):
                memory_text = self.normalize_text(
                    f"{memory.title}. {memory.problem_pattern}"
                )
                if not memory_text:
                    continue
                generated = self.generate_embedding(memory_text)
                if not self._is_valid_embedding(generated):
                    continue
                memory_embedding = generated
                memory.embedding = generated
                embedding_updated = True

            # Calculate similarity safely (guards against mismatched dimensions / bad values)
            try:
                similarity = self.calculate_similarity(
                    ticket_embedding,
                    memory_embedding,
                )
                similarity = float(similarity)
                if not math.isfinite(similarity):
                    continue
                # Clamp tiny IEEE-754 dot-product rounding overshoot (e.g. 1.0000000000000002)
                if 1.0 < similarity <= 1.0001:
                    similarity = 1.0
                elif -1.0001 <= similarity < -1.0:
                    similarity = -1.0
                if similarity < -1.0 or similarity > 1.0:
                    continue
            except (ValueError, TypeError, ZeroDivisionError):
                continue

            mem_cat = (getattr(memory, "category", None) or "").strip().lower()
            category_match = bool(
                normalized_category and mem_cat and mem_cat == normalized_category
            )

            candidates.append(
                {
                    "memory": memory,
                    "similarity_score": similarity,
                    "category_match": category_match,
                }
            )

        # STEP 5: Flush newly generated embeddings so caller transaction can commit
        if embedding_updated:
            db.flush()

        if not candidates:
            return {
                "memory": None,
                "similarity_score": 0.0,
                "memory_found": False,
                "reason": "No valid verified memory embeddings could be compared.",
                "candidates_evaluated": 0,
                "top_candidates": [],
            }

        # Rank by similarity (with category_match as tie-breaker only, never hiding cross-category matches)
        candidates.sort(
            key=lambda item: (round(item["similarity_score"], 6), item["category_match"]),
            reverse=True,
        )

        best = candidates[0]
        best_memory = best["memory"]
        best_score = best["similarity_score"]

        top_candidates = [
            {
                "memory_id": c["memory"].id,
                "title": c["memory"].title,
                "category": getattr(c["memory"], "category", None),
                "similarity_score": round(c["similarity_score"], 4),
                "category_match": c["category_match"],
            }
            for c in candidates[:3]
        ]

        # STEP 6: Reject weak matches below retrieval threshold (0.75)
        if best_score < self.threshold:
            return {
                "memory": None,
                "similarity_score": round(best_score, 4),
                "memory_found": False,
                "reason": (
                    f"Best similarity ({round(best_score, 4)}) is below the "
                    f"retrieval threshold ({self.threshold})."
                ),
                "candidates_evaluated": len(candidates),
                "top_candidates": top_candidates,
            }

        # STEP 7: Return strongest relevant verified memory
        return {
            "memory": best_memory,
            "similarity_score": round(best_score, 4),
            "memory_found": True,
            "reason": "Relevant verified collective memory retrieved.",
            "candidates_evaluated": len(candidates),
            "top_candidates": top_candidates,
        }
