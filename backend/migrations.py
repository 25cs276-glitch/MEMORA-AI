from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from database import Base
import models  # noqa: F401 - ensures all SQLAlchemy models are registered


def run_safe_migrations(engine: Engine) -> None:
    """Create new tables and add missing columns/indexes without deleting data."""
    Base.metadata.create_all(bind=engine)

    dialect = engine.dialect.name
    inspector = inspect(engine)

    column_additions = {
        "tickets": [
            ("priority", "VARCHAR(20) DEFAULT 'Medium'"),
            ("matched_memory_id", "INTEGER REFERENCES collective_memories(id) ON DELETE SET NULL"),
            ("created_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),
            ("updated_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
        ],
        "solutions": [
            ("source", "VARCHAR(50)"),
            ("similarity_score", "DOUBLE PRECISION" if dialect == "postgresql" else "FLOAT"),
            ("generation_method", "VARCHAR(50)"),
            ("review_status", "VARCHAR(30) DEFAULT 'pending'"),
            ("rejection_reason", "TEXT"),
            ("reviewed_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),
            ("reviewed_at", "TIMESTAMP"),
            ("updated_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
        ],
        "collective_memories": [
            ("category", "VARCHAR(100)"),
            ("source_ticket_id", "INTEGER REFERENCES tickets(id) ON DELETE SET NULL"),
            ("approved_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),
            ("usage_count", "INTEGER DEFAULT 0"),
            ("updated_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
        ],
        "agent_activities": [
            ("status", "VARCHAR(30) DEFAULT 'success'"),
            ("duration_ms", "DOUBLE PRECISION" if dialect == "postgresql" else "FLOAT"),
            ("error_message", "TEXT"),
        ],
    }

    with engine.begin() as conn:
        for table_name, columns in column_additions.items():
            if not inspector.has_table(table_name):
                continue
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, col_def in columns:
                if col_name not in existing_cols:
                    conn.execute(
                        text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
                    )

        # Backfill sensible defaults on existing rows without overwriting existing values
        conn.execute(text("UPDATE tickets SET priority = 'Medium' WHERE priority IS NULL"))
        conn.execute(
            text(
                "UPDATE solutions SET review_status = CASE WHEN verified THEN 'approved' ELSE 'pending' END "
                "WHERE review_status IS NULL"
            )
        )
        conn.execute(
            text("UPDATE collective_memories SET usage_count = 0 WHERE usage_count IS NULL")
        )
        conn.execute(
            text("UPDATE agent_activities SET status = 'success' WHERE status IS NULL")
        )

        index_statements = [
            "CREATE INDEX IF NOT EXISTS ix_tickets_status ON tickets (status)",
            "CREATE INDEX IF NOT EXISTS ix_tickets_category ON tickets (category)",
            "CREATE INDEX IF NOT EXISTS ix_tickets_priority ON tickets (priority)",
            "CREATE INDEX IF NOT EXISTS ix_solutions_ticket_id ON solutions (ticket_id)",
            "CREATE INDEX IF NOT EXISTS ix_solutions_review_status ON solutions (review_status)",
            "CREATE INDEX IF NOT EXISTS ix_collective_memories_verified ON collective_memories (verified)",
            "CREATE INDEX IF NOT EXISTS ix_collective_memories_category ON collective_memories (category)",
            "CREATE INDEX IF NOT EXISTS ix_agent_activities_ticket_id ON agent_activities (ticket_id)",
            "CREATE INDEX IF NOT EXISTS ix_agent_activities_agent_name ON agent_activities (agent_name)",
        ]
        for stmt in index_statements:
            conn.execute(text(stmt))
