from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    email = Column(String(150), unique=True, nullable=False, index=True)
    full_name = Column(String(150), nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(40), nullable=False, default="Regular User", index=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class Ticket(Base):
    __tablename__ = "tickets"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    category = Column(String(100), index=True)
    priority = Column(String(20), default="Medium", index=True)
    status = Column(String(50), default="open", index=True)
    matched_memory_id = Column(
        Integer,
        ForeignKey(
            "collective_memories.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_tickets_matched_memory",
        ),
        nullable=True,
    )
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class Solution(Base):
    __tablename__ = "solutions"

    id = Column(Integer, primary_key=True, index=True)
    ticket_id = Column(
        Integer,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    solution_text = Column(Text, nullable=False)
    source = Column(String(50), nullable=True)
    similarity_score = Column(Float, nullable=True)
    generation_method = Column(String(50), nullable=True)
    verified = Column(Boolean, default=False)
    review_status = Column(String(30), default="pending", index=True)
    rejection_reason = Column(Text, nullable=True)
    reviewed_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class CollectiveMemory(Base):
    __tablename__ = "collective_memories"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    problem_pattern = Column(Text, nullable=False)
    category = Column(String(100), nullable=True, index=True)
    solution = Column(Text, nullable=False)
    confidence = Column(Integer, default=0)
    verified = Column(Boolean, default=False, index=True)
    embedding = Column(JSON, nullable=True)
    source_ticket_id = Column(
        Integer,
        ForeignKey(
            "tickets.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_memories_source_ticket",
        ),
        nullable=True,
    )
    approved_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    usage_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class MemoryAudit(Base):
    __tablename__ = "memory_audits"

    id = Column(Integer, primary_key=True, index=True)
    memory_id = Column(
        Integer,
        ForeignKey("collective_memories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ticket_id = Column(
        Integer,
        ForeignKey("tickets.id", ondelete="SET NULL"),
        nullable=True,
    )
    action = Column(String(50), nullable=False)
    previous_solution = Column(Text, nullable=True)
    new_solution = Column(Text, nullable=True)
    previous_confidence = Column(Integer, nullable=True)
    new_confidence = Column(Integer, nullable=True)
    similarity_score = Column(Float, nullable=True)
    actor_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_name = Column(String(150), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AgentActivity(Base):
    __tablename__ = "agent_activities"

    id = Column(Integer, primary_key=True, index=True)
    ticket_id = Column(
        Integer,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    agent_name = Column(String(100), nullable=False, index=True)
    action = Column(String(255), nullable=False)
    status = Column(String(30), default="success")
    duration_ms = Column(Float, nullable=True)
    error_message = Column(Text, nullable=True)
    details = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class SecurityAuditLog(Base):
    __tablename__ = "security_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    username = Column(String(80), nullable=True)
    action = Column(String(100), nullable=False, index=True)
    resource = Column(String(100), nullable=True)
    status = Column(String(30), nullable=False)
    details = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MekoMemoryOutbox(Base):
    """Transactional queue for approved learning writes to Meko Cloud."""

    __tablename__ = "meko_memory_outbox"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_meko_memory_outbox_idempotency_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    idempotency_key = Column(String(160), nullable=False)
    ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    memory_id = Column(Integer, ForeignKey("collective_memories.id", ondelete="SET NULL"), nullable=True)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    memory_text = Column(Text, nullable=False)
    metadata_json = Column(JSON, nullable=False, default=dict)
    operation = Column(String(20), nullable=False, default="add")
    status = Column(String(20), nullable=False, default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    meko_memory_id = Column(String(255), nullable=True)
    shared = Column(Boolean, nullable=False, default=False)
    last_error = Column(Text, nullable=True)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


Index("ix_tickets_status_category", Ticket.status, Ticket.category)
Index("ix_solutions_ticket_review", Solution.ticket_id, Solution.review_status)
