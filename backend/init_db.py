"""Explicit local-development initializer for the legacy additive schema tool."""

import argparse
import os

from sqlalchemy import text

from database import engine
from migrations import run_safe_migrations


def init_database(confirm_target: str) -> None:
    """Run the legacy additive initializer only after an explicit target check."""
    if os.getenv("MEMORA_ENV", "development").strip().lower() == "production":
        raise SystemExit("Refusing legacy initialization in MEMORA_ENV=production.")

    configured_target = engine.url.database or ":memory:"
    if confirm_target != configured_target:
        raise SystemExit("Refusing initialization: confirmation does not match configured database.")

    if engine.dialect.name == "postgresql":
        with engine.connect() as connection:
            actual_target = connection.execute(text("SELECT current_database()")).scalar_one()
        if actual_target != confirm_target:
            raise SystemExit("Refusing initialization: current_database() does not match confirmation.")

    run_safe_migrations(engine)
    print(f"Local-development database initialization completed for {confirm_target}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-target",
        required=True,
        help="Repeat the configured database name to confirm local initialization.",
    )
    arguments = parser.parse_args()
    init_database(arguments.confirm_target)
