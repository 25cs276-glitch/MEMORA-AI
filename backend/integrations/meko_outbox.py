"""Durable, retryable delivery of human-approved solutions to Meko."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from integrations.meko_client import (
    MekoMCPClient,
    MekoSettings,
    MekoUnavailable,
    extract_conversation_id,
    extract_search_hits,
)
from models import MekoMemoryOutbox

logger = logging.getLogger("memora.meko.outbox")


def enqueue_approved_learning(
    db: Session,
    *,
    ticket_id: int,
    memory_id: int,
    actor_id: int | None,
    title: str,
    problem_pattern: str,
    solution: str,
    category: str | None,
    operation: str = "add",
    existing_meko_memory_id: str | None = None,
) -> MekoMemoryOutbox:
    """Add a row in the caller's transaction; duplicate approvals are idempotent."""
    if db.get_bind().dialect.name == "postgresql":
        # Serialize edits to one local memory across API workers. The transaction
        # lock is released with the approval transaction.
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": 0x4D454B4F00000000 + int(memory_id)},
        )
    source_key = f"memora-ticket-{ticket_id}-approved-memory-{memory_id}"
    existing = (
        db.query(MekoMemoryOutbox)
        .filter(MekoMemoryOutbox.idempotency_key == source_key)
        .first()
    )
    if existing:
        return existing
    # Coalesce concurrent/unprocessed edits to one local collective memory.
    pending = (
        db.query(MekoMemoryOutbox)
        .filter(
            MekoMemoryOutbox.memory_id == memory_id,
            MekoMemoryOutbox.status.in_(["pending", "retry"]),
        )
        .order_by(MekoMemoryOutbox.id.desc())
        .first()
    )
    if pending:
        pending.ticket_id = ticket_id
        pending.actor_id = actor_id
        pending.memory_text = (
            f"MEMORA_SOURCE_KEY: {pending.idempotency_key}\n"
            f"Title: {title}\nCategory: {category or 'Uncategorized'}\n"
            f"Problem: {problem_pattern}\nApproved solution: {solution}"
        )
        pending.metadata_json = {
            "source": "MEMORA-AI", "source_key": pending.idempotency_key,
            "source_ticket_id": ticket_id, "local_memory_id": memory_id,
            "category": category, "title": title, "problem_pattern": problem_pattern,
            "solution": solution,
            "memora_verified": True, "review_status": "approved",
        }
        return pending
    prior_success = (
        db.query(MekoMemoryOutbox)
        .filter(
            MekoMemoryOutbox.memory_id == memory_id,
            MekoMemoryOutbox.status == "succeeded",
            MekoMemoryOutbox.meko_memory_id.isnot(None),
        )
        .order_by(MekoMemoryOutbox.id.desc())
        .first()
    )
    if prior_success:
        operation = "update"
        existing_meko_memory_id = prior_success.meko_memory_id
    metadata = {
        "source": "MEMORA-AI",
        "source_key": source_key,
        "source_ticket_id": ticket_id,
        "local_memory_id": memory_id,
        "category": category,
        "title": title,
        "problem_pattern": problem_pattern,
        "solution": solution,
        "memora_verified": True,
        "review_status": "approved",
    }
    row = MekoMemoryOutbox(
        idempotency_key=source_key,
        ticket_id=ticket_id,
        memory_id=memory_id,
        actor_id=actor_id,
        memory_text=(
            f"MEMORA_SOURCE_KEY: {source_key}\n"
            f"Title: {title}\nCategory: {category or 'Uncategorized'}\n"
            f"Problem: {problem_pattern}\nApproved solution: {solution}"
        ),
        metadata_json=metadata,
        operation=operation,
        meko_memory_id=existing_meko_memory_id,
        status="pending",
    )
    db.add(row)
    return row


def _find_marker(payload: Any, source_key: str) -> str | None:
    """Best-effort reconciliation for the crash-after-remote-write window."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("detail"):
        return None
    hits = extract_search_hits(payload, "memory")
    for hit in hits:
        metadata = hit.get("metadata") or {}
        haystack = " ".join((str(hit.get("id", "")), str(hit.get("solution", "")),
                              str(hit.get("source_key", "")), str(metadata)))
        if source_key in haystack:
            return str(hit.get("id") or metadata.get("memory_id") or "") or None
    return None


def process_one(db: Session, client: MekoMCPClient | None = None) -> bool:
    """Deliver the next eligible row. Returns whether a row was processed."""
    client = client or MekoMCPClient()
    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=max(60.0, client.settings.timeout * 3))
    # Recover work left in `processing` by a worker crash or process restart.
    stale_rows = (
        db.query(MekoMemoryOutbox)
        .filter(
            MekoMemoryOutbox.status == "processing",
            MekoMemoryOutbox.updated_at < stale_before,
        )
        .all()
    )
    for stale_row in stale_rows:
        stale_row.status = "retry"
        stale_row.next_attempt_at = now
        stale_row.last_error = "WorkerRestartRecovery"
    db.commit()
    query = (
        db.query(MekoMemoryOutbox)
        .filter(
            MekoMemoryOutbox.status.in_(["pending", "retry"]),
            or_(MekoMemoryOutbox.next_attempt_at.is_(None), MekoMemoryOutbox.next_attempt_at <= now),
        )
        .order_by(MekoMemoryOutbox.id)
    )
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    row = query.first()
    if row is None:
        return False

    row.status = "processing"
    row.attempts = (row.attempts or 0) + 1
    row.last_error = None
    db.commit()
    db.refresh(row)

    source_key = row.idempotency_key
    try:
        # memory_add has no server-side idempotency. Reconcile first on every
        # attempt so a process crash after acceptance does not blindly duplicate.
        conversation = client.create_conversation(
            f"memora-approved-{source_key}",
            f"MEMORA approved learning for ticket {row.ticket_id}",
            metadata={
                "source": "MEMORA-AI",
                "source_key": source_key,
                "ticket_id": row.ticket_id,
            },
        )
        write_conversation_id = extract_conversation_id(conversation)
        if not write_conversation_id:
            raise MekoUnavailable(
                "Meko conversation creation did not return a UUID identifier."
            )
        prior = client.memory_search(
            source_key,
            limit=10,
            conversation_id=write_conversation_id,
        )
        meko_id = _find_marker(prior, source_key)
        if not meko_id:
            if row.operation == "update" and row.meko_memory_id:
                client.memory_update(
                    row.meko_memory_id,
                    row.memory_text,
                    conversation_id=write_conversation_id,
                )
                meko_id = row.meko_memory_id
            else:
                result = client.memory_add(
                    row.memory_text,
                    conversation_id=write_conversation_id,
                    source_key=source_key,
                    ticket_id=row.ticket_id,
                    local_memory_id=row.memory_id or 0,
                    category=(row.metadata_json or {}).get("category"),
                )
                if isinstance(result, dict):
                    nested = result.get("memory") if isinstance(result.get("memory"), dict) else {}
                    meko_id = str(result.get("memory_id") or result.get("id") or nested.get("id") or "") or None

        if not meko_id:
            raise MekoUnavailable("Meko did not confirm the approved memory identifier.")

        shared = False
        if client.settings.promote_approved_memories and meko_id:
            client.promote([meko_id])
            shared = True

        row.status = "succeeded"
        row.meko_memory_id = meko_id
        row.shared = shared
        row.last_error = None
        row.next_attempt_at = None
        db.commit()
        return True
    except Exception as exc:
        db.rollback()
        failed = db.query(MekoMemoryOutbox).filter(MekoMemoryOutbox.id == row.id).first()
        if failed is not None:
            wait_seconds = min(3600, 15 * (2 ** min(max(failed.attempts - 1, 0), 8)))
            failed.status = "failed" if failed.attempts >= 10 else "retry"
            failed.last_error = type(exc).__name__
            failed.next_attempt_at = (
                None if failed.status == "failed"
                else datetime.now(timezone.utc) + timedelta(seconds=wait_seconds)
            )
            db.commit()
        logger.warning("Meko approved-memory delivery failed; retry queued (%s).", type(exc).__name__)
        return True
