"""Opt-in PostgreSQL race test; it only accepts the approved disposable DB."""

import asyncio
import secrets
import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import main
import database
from models import SecurityAuditLog, User
from security import rate_limiter


pytestmark = pytest.mark.skipif(
    not os.getenv("MEMORA_TEST_DATABASE_URL"),
    reason="Set MEMORA_TEST_DATABASE_URL to run the disposable PostgreSQL test.",
)


def test_simultaneous_bootstrap_requests_create_exactly_one_admin():
    url_text = os.environ["MEMORA_TEST_DATABASE_URL"]
    url = make_url(url_text)
    assert url.database == "memora_ai_test", "Only memora_ai_test is permitted."

    assert database.engine.url.database == "memora_ai_test"
    engine = create_engine(url, poolclass=NullPool, pool_pre_ping=True)

    def add_database_guard(target_engine):
        @event.listens_for(target_engine, "connect")
        def verify_database_on_each_connection(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("SELECT current_database()")
            actual = cursor.fetchone()[0]
            cursor.close()
            if actual != "memora_ai_test":
                raise RuntimeError("SAFETY STOP: test connection reached a different database.")

    add_database_guard(engine)
    app_backend_pids = set()

    @event.listens_for(database.engine, "connect")
    def verify_application_connection(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("SELECT current_database(), pg_backend_pid()")
        actual, backend_pid = cursor.fetchone()
        cursor.close()
        if actual != "memora_ai_test":
            raise RuntimeError("SAFETY STOP: application session reached another database.")
        app_backend_pids.add(backend_pid)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    username = f"phase9_race_{uuid4().hex[:12]}"
    email = f"{username}@test.invalid"
    temporary_password = secrets.token_urlsafe(24)

    try:
        with engine.connect() as connection:
            actual = connection.execute(text("SELECT current_database()")).scalar_one()
            assert actual == "memora_ai_test"
            assert connection.execute(select(User.id).limit(1)).first() is None, (
                "The disposable test database must be empty before the bootstrap race test."
            )

        rate_limiter.reset()

        async def submit_bootstrap_requests():
            class RequestBarrier:
                def __init__(self, inner_app):
                    self.inner_app = inner_app
                    self.arrivals = 0
                    self.release = asyncio.Event()

                async def __call__(self, scope, receive, send):
                    if scope["type"] == "http" and scope["path"] == "/api/auth/bootstrap":
                        self.arrivals += 1
                        if self.arrivals == 2:
                            self.release.set()
                        await asyncio.wait_for(self.release.wait(), timeout=20)
                    await self.inner_app(scope, receive, send)

            transport = httpx.ASGITransport(app=RequestBarrier(main.app))
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                payload = {
                    "username": username,
                    "email": email,
                    "full_name": "Phase 9 concurrent bootstrap test",
                    "password": temporary_password,
                }
                return await asyncio.gather(
                    client.post("/api/auth/bootstrap", json=payload),
                    client.post("/api/auth/bootstrap", json=payload),
                )

        responses = asyncio.run(submit_bootstrap_requests())

        assert sorted(response.status_code for response in responses) == [201, 403]
        assert len(app_backend_pids) >= 2, "Requests must use separate PostgreSQL backend connections."
        with sessions() as db:
            created = db.query(User).filter(User.username == username).all()
            assert len(created) == 1
            assert created[0].role == "Administrator"
    finally:
        # Remove only the uniquely named account and audit row created by this test.
        with sessions() as db:
            created = db.query(User).filter(User.username == username).first()
            if created:
                db.query(SecurityAuditLog).filter(
                    SecurityAuditLog.user_id == created.id,
                    SecurityAuditLog.action == "admin_bootstrap",
                ).delete(synchronize_session=False)
                db.delete(created)
                db.commit()
        engine.dispose()
