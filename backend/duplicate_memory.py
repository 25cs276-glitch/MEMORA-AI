"""Conservative collective-memory matching within the caller's transaction."""

import hashlib
import json
import re
import unicodedata

from sqlalchemy import text

from models import CollectiveMemory

# All application memory creators must acquire this lock before lookup and insert.
MEMORY_CREATION_LOCK = 0x4D454D4F52414455


def normalized_problem_text(value: str | None) -> str:
    # Preserve case, punctuation, codes, negations and device identifiers.
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', value or '')).strip()


def normalized_category(value: str | None) -> str:
    return normalized_problem_text(value).casefold()


def problem_fingerprint(category, title, problem):
    parts = [normalized_category(category), normalized_problem_text(title),
             normalized_problem_text(problem)]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def compatible_solution(left, right):
    # Solution text may contain case-sensitive commands. Only normalize line endings.
    def normalize(value):
        return unicodedata.normalize('NFC', value or '').replace('\r\n', '\n').strip()
    return bool(normalize(left)) and normalize(left) == normalize(right)


def lock_memory_creation(db):
    if db.get_bind().dialect.name == 'postgresql':
        if db.connection().get_isolation_level() != 'READ COMMITTED':
            raise RuntimeError('Memory creation requires READ COMMITTED isolation')
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': MEMORY_CREATION_LOCK})


def find_memory_match(db, *, category, title, problem, solution, search, confirmed_ids=()):
    """Return (existing memory, review IDs, reason). Caller holds the lock until commit."""
    lock_memory_creation(db)
    fingerprint = problem_fingerprint(category, title, problem)
    category_key = normalized_category(category)
    exact = []
    # Stream rather than retaining the entire collection in memory. The scan is complete
    # so an exact match cannot be missed by the ranked search's result limit.
    for memory in (db.query(CollectiveMemory).filter(CollectiveMemory.verified.is_(True))
                   .order_by(CollectiveMemory.id).yield_per(200)):
        if normalized_category(memory.category) == category_key and problem_fingerprint(
                memory.category, memory.title, memory.problem_pattern) == fingerprint:
            exact.append(memory)
    if exact:
        compatible = [m for m in exact if compatible_solution(m.solution, solution)]
        # Identical solutions always reuse an existing memory. Conflicting solutions
        # require explicit review even when another exact match is compatible.
        confirmed = set(confirmed_ids or ())
        conflicts = [m.id for m in exact if not compatible_solution(m.solution, solution)]
        unresolved = [memory_id for memory_id in conflicts if memory_id not in confirmed]
        if unresolved:
            return None, unresolved, 'exact_problem_with_conflicting_or_multiple_solutions'
        if compatible:
            return compatible[0], [], None
        return None, [], None

    try:
        result = search(f'{title} {problem}', db, category, strict_technical=False)
    except TypeError:
        result = search(f'{title} {problem}', db, category)
    if result.get('reason') == 'Collective memory text search is unavailable.':
        raise RuntimeError('Duplicate candidate search is unavailable')
    ids = [item['memory_id'] for item in result.get('top_candidates', [])]
    unconfirmed = [memory_id for memory_id in ids if memory_id not in set(confirmed_ids)]
    if unconfirmed:
        return None, unconfirmed, 'similar_problem_requires_review'
    return None, [], None
