import math
import re
import logging
import unicodedata
from sqlalchemy import func, literal_column, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from duplicate_memory import compatible_solution
from models import CollectiveMemory
from privacy import redact_sensitive_text

logger = logging.getLogger(__name__)


class MemoryRetrievalAgent:
    """Retrieves the strongest relevant verified collective memory using cosine similarity."""

    _GENERIC_LEXICAL_TERMS = frozenset({
        "issue", "problem", "error", "laptop", "computer", "device",
        "system", "machine", "windows", "working", "work", "failed",
        "failing", "fails", "cannot", "unable", "after", "when",
        "during", "using", "ticket", "support", "help", "fix", "check",
    })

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
        cleaned = unicodedata.normalize("NFC", text).strip()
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

    _STOP_WORDS = frozenset(
        'a an and are as at be been but by can could does for from has have in is it '
        'my not of on or our the their this to was when with would issue problem '
        'help using unable keeps'.split()
    )

    _NEGATION_STOP_WORDS = frozenset(
        'a an and are as at be been but by can could do does did for from has have had '
        'is it my of on or our the their this to was were will would should'.split()
    )

    _CONTRACTIONS = (
        (r"\bcan't\b", "cannot"),
        (r"\bwon't\b", "will not"),
        (r"\bdon't\b", "do not"),
        (r"\bdoesn't\b", "does not"),
        (r"\bdidn't\b", "did not"),
        (r"\bisn't\b", "is not"),
        (r"\baren't\b", "are not"),
        (r"\bwasn't\b", "was not"),
        (r"\bweren't\b", "were not"),
        (r"\bhasn't\b", "has not"),
        (r"\bhaven't\b", "have not"),
        (r"\bcouldn't\b", "could not"),
        (r"\bshouldn't\b", "should not"),
        (r"\bwouldn't\b", "would not"),
    )

    @classmethod
    def _search_terms(cls, text):
        return set(re.findall(r'[a-z0-9]{2,}', (text or '').casefold())) - cls._STOP_WORDS

    @staticmethod
    def _normalize_exact(text: str) -> str:
        cleaned = MemoryRetrievalAgent.normalize_text(text)
        # Normalize punctuation/spacing uniformly while preserving alphanumeric/command tokens
        cleaned = re.sub(r"\s*[\.\,\;\:]+\s*", " ", cleaned)
        return re.sub(r"\s+", " ", cleaned).strip().casefold()

    @staticmethod
    def _extract_technical_signals(text: str) -> dict[str, set[str]]:
        raw = MemoryRetrievalAgent.normalize_text(text)
        lower = raw.casefold()
        commands_and_flags = set(
            re.findall(r"(?:^|(?<=[\s(\"'`]))(/[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*|--?[A-Za-z0-9][A-Za-z0-9\-]*)", raw)
        )
        codes = set(
            re.findall(r"\b(?=[a-z0-9_]*[a-z])(?=[a-z0-9_]*\d)[a-z0-9_]{2,}\b", lower)
        )
        codes.update(re.findall(r"\b[a-z]+_[a-z0-9_]+\b", lower))
        numbers = set(re.findall(r"\b\d+(?:\.\d+)*\b", lower))
        strict_numbers = set(re.findall(r"\b\d+\.\d+(?:\.\d+)*\b", lower))
        for match in re.finditer(
            r"\b(?:port|error|err|code|http|status|version|ver|v|tls|ssl|kb|terminal|room|step|line)\s*#?:?\s*(\d+(?:\.\d+)*)\b",
            lower,
        ):
            strict_numbers.add(match.group(1))
        return {
            "commands_and_flags": commands_and_flags,
            "codes": codes,
            "numbers": numbers,
            "strict_numbers": strict_numbers,
        }

    @classmethod
    def _polarity_sets(cls, text: str) -> tuple[set[str], set[str]]:
        lower = cls.normalize_text(text).casefold()
        for pattern, replacement in cls._CONTRACTIONS:
            lower = re.sub(pattern, replacement, lower)
        tokens = re.findall(r"[a-z0-9]+", lower)

        def stem(word: str) -> str:
            for suffix in ("ies", "ing", "ed", "es", "s"):
                if len(word) > len(suffix) + 3 and word.endswith(suffix):
                    return word[:-len(suffix)] + ("y" if suffix == "ies" else "")
            if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
                return word[:-1]
            return word

        negation_cues = {"not", "no", "never", "without", "cannot", "neither", "nor", "unable"}
        negated: set[str] = set()
        positive: set[str] = set()
        negated_indices: set[int] = set()

        for idx, tok in enumerate(tokens):
            if tok in negation_cues:
                # Capture up to 3 content tokens after negation cue
                for j in range(idx + 1, min(idx + 4, len(tokens))):
                    negated_indices.add(j)
                # Capture clause subject immediately before "does not" / "is not" / "not"
                if idx > 0 and tokens[idx - 1] in {"does", "do", "did", "is", "are", "was", "were", "will", "can", "could", "should", "would"}:
                    for j in range(max(0, idx - 3), idx - 1):
                        negated_indices.add(j)

        for idx, tok in enumerate(tokens):
            if tok in negation_cues or tok in cls._NEGATION_STOP_WORDS or len(tok) < 2:
                continue
            norm = stem(tok)
            if idx in negated_indices:
                negated.add(norm)
            else:
                positive.add(norm)

        return positive, negated

    @classmethod
    def _is_lexically_compatible(cls, query_text: str, memory_text: str) -> bool:
        q_sig = cls._extract_technical_signals(query_text)
        m_sig = cls._extract_technical_signals(memory_text)

        if q_sig["commands_and_flags"] != m_sig["commands_and_flags"]:
            return False
        if q_sig["codes"] != m_sig["codes"]:
            return False
        if q_sig["strict_numbers"] != m_sig["strict_numbers"]:
            return False
        if q_sig["numbers"] and m_sig["numbers"] and q_sig["numbers"] != m_sig["numbers"]:
            return False

        q_pos, q_neg = cls._polarity_sets(query_text)
        m_pos, m_neg = cls._polarity_sets(memory_text)
        # Conflict if a shared concept is negated in one text and exclusively positive in the other
        if ((q_neg & m_pos) - m_neg) or ((m_neg & q_pos) - q_neg):
            return False
        return True

    def retrieve_text_memory(
        self,
        ticket_text: str,
        db: Session,
        category: str | None = None,
        *,
        limit: int = 3,
        strict_technical: bool = True,
    ):
        """Isolate search errors so a failed query does not abort the caller's transaction."""
        try:
            with db.begin_nested():
                return self._retrieve_text_memory(
                    ticket_text,
                    db,
                    category,
                    limit=limit,
                    strict_technical=strict_technical,
                )
        except SQLAlchemyError as exc:
            logger.warning('Memory text search failed (%s)', type(exc).__name__)
            return {
                'memory': None, 'similarity_score': None, 'memory_found': False,
                'reason': 'Collective memory text search is unavailable.',
                'candidates_evaluated': 0, 'top_candidates': [],
                'similarity_score_kind': 'postgres_text_rank', 'text_search_rank': None,
                'conflict_detected': False, 'conflicting_memory_ids': [],
            }

    def _retrieve_text_memory(
        self,
        ticket_text: str,
        db: Session,
        category: str | None = None,
        *,
        limit: int = 3,
        strict_technical: bool = True,
    ):
        """Find reviewed memories using PostgreSQL full-text search, without embeddings.

        The rank is lexical evidence and must never be used as cosine similarity.
        """
        sanitized_ticket_text = redact_sensitive_text(ticket_text) or ticket_text
        terms = sorted(self._search_terms(sanitized_ticket_text))[:48]
        empty = {
            'memory': None, 'similarity_score': None, 'memory_found': False,
            'reason': 'No sufficiently relevant verified collective memory found.',
            'candidates_evaluated': 0, 'top_candidates': [],
            'similarity_score_kind': 'postgres_text_rank', 'text_search_rank': None,
            'conflict_detected': False, 'conflicting_memory_ids': [],
        }
        if not terms:
            return empty

        fields = (CollectiveMemory.title, CollectiveMemory.problem_pattern,
                  CollectiveMemory.category, CollectiveMemory.solution)
        query = db.query(CollectiveMemory).filter(
            CollectiveMemory.verified.is_(True),
            func.length(func.trim(CollectiveMemory.solution)) > 0,
        )
        category_norm = (category or '').strip().casefold()
        if category_norm:
            query = query.filter(or_(
                CollectiveMemory.category.is_(None),
                func.trim(CollectiveMemory.category) == '',
                func.lower(func.trim(CollectiveMemory.category)) == category_norm,
            ))

        if db.get_bind().dialect.name == 'postgresql':
            config = literal_column("'english'::regconfig")
            vectors = [func.setweight(func.to_tsvector(config, func.coalesce(field, '')),
                                      literal_column(f"'{weight}'::\"char\""))
                       for field, weight in zip(fields, ('A', 'A', 'B', 'C'))]
            vector = vectors[0].op('||')(vectors[1]).op('||')(vectors[2]).op('||')(vectors[3])
            # Terms contain only ASCII letters and digits, so they cannot add query operators.
            tsquery = func.websearch_to_tsquery(config, ' OR '.join(terms))
            rank = func.ts_rank_cd(vector, tsquery, 32).label('text_rank')
            rows = (query.add_columns(rank).filter(vector.op('@@')(tsquery))
                    .order_by(rank.desc(), CollectiveMemory.id).limit(100).all())
        else:
            # Portable candidate selection for isolated SQLite tests and local development.
            matches = [func.lower(func.coalesce(field, '')).contains(term, autoescape=True)
                       for field in fields for term in terms]
            rows = [(memory, 0.0) for memory in query.filter(or_(*matches))
                    .order_by(CollectiveMemory.id).limit(100).all()]

        exact_query = self._normalize_exact(sanitized_ticket_text)
        query_signals = self._extract_technical_signals(sanitized_ticket_text)
        exact_matches = []
        candidates = []

        for memory, rank_value in rows:
            memory_problem = f'{memory.title}. {memory.problem_pattern}'
            if strict_technical:
                if self._normalize_exact(memory_problem) == exact_query and (
                    self._extract_technical_signals(memory_problem) == query_signals
                ):
                    exact_matches.append((float(rank_value) if rank_value else 1.0, memory))
                    continue
                if not self._is_lexically_compatible(ticket_text, memory_problem):
                    continue

            problem_terms = self._search_terms(f'{memory.title} {memory.problem_pattern}')
            solution_terms = self._search_terms(memory.solution)
            shared_problem = set(terms) & problem_terms
            problem_overlap = len(shared_problem)
            solution_overlap = len(set(terms) & solution_terms)
            if strict_technical:
                domain_overlap = len(shared_problem - self._GENERIC_LEXICAL_TERMS)
                if problem_overlap < 2 or domain_overlap < 2:
                    continue
            else:
                # Category alone cannot establish relevance. Require multiple problem terms,
                # or a problem term corroborated by the solution.
                if problem_overlap < 2 and not (problem_overlap >= 1 and solution_overlap >= 1):
                    continue
            lexical_rank = float(rank_value) if rank_value else float(problem_overlap + 0.25 * solution_overlap)
            candidates.append((lexical_rank, problem_overlap, memory))

        if exact_matches:
            exact_matches.sort(key=lambda item: (item[0], -item[1].id), reverse=True)
            primary_rank, primary_memory = exact_matches[0]
            conflicting = [
                mem for _, mem in exact_matches[1:]
                if not compatible_solution(primary_memory.solution, mem.solution)
            ]
            if conflicting:
                conflict_ids = [primary_memory.id] + [m.id for m in conflicting]
                return {
                    **empty,
                    'candidates_evaluated': len(rows),
                    'similarity_score_kind': 'postgres_exact_match',
                    'conflict_detected': True,
                    'conflicting_memory_ids': conflict_ids,
                    'top_candidates': [
                        {'memory_id': mem.id, 'title': mem.title, 'category': mem.category,
                         'text_search_rank': rank}
                        for rank, mem in exact_matches[:3]
                    ],
                    'reason': 'Conflicting verified solutions exist for this exact repeated problem; human review is required.',
                }
            return {
                **empty,
                'memory': primary_memory,
                'memory_found': True,
                'similarity_score': None,
                'similarity_score_kind': 'postgres_exact_match',
                'exact_match': True,
                'text_search_rank': primary_rank,
                'candidates_evaluated': len(rows),
                'top_candidates': [
                    {'memory_id': mem.id, 'title': mem.title, 'category': mem.category,
                     'text_search_rank': rank}
                    for rank, mem in exact_matches[:3]
                ],
                'matches': [
                    {'memory': mem, 'text_search_rank': rank}
                    for rank, mem in exact_matches[:limit]
                ],
                'reason': 'Exact repeated ticket matched a verified collective memory.',
            }

        candidates.sort(key=lambda item: (item[0], item[1], -item[2].id), reverse=True)
        result = {**empty, 'candidates_evaluated': len(rows)}
        result['top_candidates'] = [
            {'memory_id': memory.id, 'title': memory.title, 'category': memory.category,
             'text_search_rank': rank}
            for rank, _, memory in candidates[:3]
        ]
        result['matches'] = [
            {'memory': memory, 'text_search_rank': rank}
            for rank, _, memory in candidates[:limit]
        ]
        if candidates:
            rank, _, memory = candidates[0]
            if strict_technical:
                # Prevent silent reuse when near-tied top candidates propose conflicting solutions
                near_top = [
                    mem for cand_rank, _, mem in candidates[1:5]
                    if cand_rank >= rank * 0.90 and not compatible_solution(memory.solution, mem.solution)
                    and self._search_terms(f'{mem.title} {mem.problem_pattern}') == self._search_terms(f'{memory.title} {memory.problem_pattern}')
                ]
                if near_top:
                    result['conflict_detected'] = True
                    result['conflicting_memory_ids'] = [memory.id] + [m.id for m in near_top]
                    result['reason'] = 'Conflicting verified memories match this ticket; human review is required.'
                    return result
            result.update(memory=memory, memory_found=True, text_search_rank=rank,
                          reason='Relevant verified collective memory retrieved by text search.')
        return result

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
            return self.retrieve_text_memory(normalized_query, db, category)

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
