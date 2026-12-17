import asyncio

import pytest

import main
import migrations
import migrate_db


def test_application_lifespan_does_not_run_schema_migrations(monkeypatch):
    monkeypatch.setenv("MEMORA_SKIP_MODEL_WARMUP", "1")

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("normal application startup must not run schema migrations")

    monkeypatch.setattr(migrations, "run_safe_migrations", fail_if_called)

    async def enter_lifespan():
        async with main.lifespan(main.app):
            pass

    asyncio.run(enter_lifespan())


def test_explicit_migration_command_rejects_mismatched_database_before_connect(monkeypatch):
    monkeypatch.setenv(
        "MEMORA_MIGRATION_DATABASE_URL",
        "postgresql+psycopg://localhost/memora_ai",
    )
    monkeypatch.setenv("MEMORA_MIGRATION_TARGET", "memora_ai_test")
    monkeypatch.setattr("sys.argv", ["migrate_db.py", "upgrade", "head"])

    with pytest.raises(SystemExit) as error:
        migrate_db.main()

    assert error.value.code == 2
