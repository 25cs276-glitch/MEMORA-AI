"""Alembic environment requiring an explicitly named migration target."""

import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database import Base  # noqa: E402
import models  # noqa: F401,E402

config = context.config
target_metadata = Base.metadata


def get_target_url():
    url_text = os.getenv("MEMORA_MIGRATION_DATABASE_URL", "").strip()
    expected_database = os.getenv("MEMORA_MIGRATION_TARGET", "").strip()
    if not url_text or not expected_database:
        raise RuntimeError(
            "Set MEMORA_MIGRATION_DATABASE_URL and MEMORA_MIGRATION_TARGET explicitly."
        )
    url = make_url(url_text)
    if url.database != expected_database:
        raise RuntimeError("Migration URL database does not match MEMORA_MIGRATION_TARGET.")
    return url, expected_database


def run_migrations_online():
    url, expected_database = get_target_url()
    connectable = create_engine(url, poolclass=NullPool, pool_pre_ping=True)
    try:
        with connectable.connect() as connection:
            if connection.dialect.name == "postgresql":
                actual_database = connection.execute(
                    text("SELECT current_database()")
                ).scalar_one()
                if actual_database != expected_database:
                    raise RuntimeError(
                        "Migration stopped: current_database() does not match the explicit target."
                    )
                # SQLAlchemy 2.x autobegins a transaction for the identity SELECT.
                # Finish that read transaction so Alembic owns the migration transaction.
                connection.commit()

            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                transaction_per_migration=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


run_migrations_online()
