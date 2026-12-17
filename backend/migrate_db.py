"""Run an Alembic revision against an explicitly named database target."""

import argparse
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("upgrade", "current", "history"))
    parser.add_argument("revision", nargs="?", default="head")
    args = parser.parse_args()

    url_text = os.getenv("MEMORA_MIGRATION_DATABASE_URL", "").strip()
    expected_database = os.getenv("MEMORA_MIGRATION_TARGET", "").strip()
    if not url_text or not expected_database:
        parser.error(
            "Set MEMORA_MIGRATION_DATABASE_URL and MEMORA_MIGRATION_TARGET explicitly."
        )
    if make_url(url_text).database != expected_database:
        parser.error("Migration URL database does not match MEMORA_MIGRATION_TARGET.")

    config = Config(str(Path(__file__).with_name("alembic.ini")))
    config.set_main_option("script_location", str(Path(__file__).with_name("alembic")))
    if args.action == "upgrade":
        command.upgrade(config, args.revision)
    elif args.action == "current":
        command.current(config, verbose=True)
    else:
        command.history(config, verbose=True)


if __name__ == "__main__":
    main()
