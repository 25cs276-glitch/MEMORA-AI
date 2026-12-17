from types import SimpleNamespace

from main import _BOOTSTRAP_LOCK_ID, acquire_bootstrap_lock


class FakePostgresSession:
    def __init__(self):
        self.calls = []

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def execute(self, statement, parameters):
        self.calls.append((str(statement), parameters))


def test_bootstrap_uses_transaction_scoped_postgres_advisory_lock():
    db = FakePostgresSession()

    acquire_bootstrap_lock(db)

    assert len(db.calls) == 1
    statement, parameters = db.calls[0]
    assert "pg_advisory_xact_lock" in statement
    assert parameters == {"lock_id": _BOOTSTRAP_LOCK_ID}
