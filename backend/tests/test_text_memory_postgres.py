"""Opt-in tests for a freshly created, loopback-only PostgreSQL test database."""

import os
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, insert, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from agents.memory_retrieval_agent import MemoryRetrievalAgent
from agents.orchestrator import MEMORAOrchestrator
from agents.solution_agent import SolutionAgent
from agents.verification_agent import VerificationAgent
from database import Base
from models import CollectiveMemory
from types import SimpleNamespace


@pytest.fixture(scope='module')
def pg_engine():
    raw = os.getenv('MEMORA_TEST_POSTGRES_URL')
    if not raw or os.getenv('MEMORA_ISOLATED_PG_TEST') != '1':
        pytest.skip('Disposable PostgreSQL test database not explicitly configured')
    url = make_url(raw)
    if (url.drivername != 'postgresql+psycopg' or url.host != '127.0.0.1'
            or not re.fullmatch(r'memora_text_search_test(?:_run[0-9]+)?', url.database or '') or not url.port):
        pytest.fail('Expected an explicitly named loopback PostgreSQL test database')
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            if connection.scalar(text('SELECT current_database()')) != url.database:
                pytest.fail('Unexpected test database')
        if inspect(engine).get_table_names():
            pytest.fail('Test database must be newly created and empty')
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def pg_session(pg_engine):
    with pg_engine.connect() as connection:
        transaction = connection.begin()
        try:
            with Session(bind=connection, join_transaction_mode='create_savepoint') as session:
                yield session
        finally:
            transaction.rollback()


def search_agent():
    return MemoryRetrievalAgent(lambda _: None, lambda *_: pytest.fail('Unexpected cosine call'))


def memory(**overrides):
    values = dict(title='Printer paper jam', problem_pattern='Printer paper stuck in tray',
                  category='Hardware Issue', solution='Clear the paper tray.', verified=True)
    values.update(overrides)
    return CollectiveMemory(**values)


def test_native_search_filters_and_ranks(pg_session):
    best = memory()
    pg_session.add_all([
        best,
        memory(title='Printer paper feed failure', problem_pattern='Paper feed rollers worn'),
        memory(verified=False), memory(solution='  '), memory(category='Network Issue'),
        memory(title='Battery charging failure', problem_pattern='Battery power drains',
               solution='Check the charger.'),
    ])
    pg_session.flush()
    result = search_agent().retrieve_memory('Printer paper jam', pg_session, 'Hardware Issue')
    assert result['memory'].id == best.id
    assert result['similarity_score'] is None
    assert result['similarity_score_kind'] == 'postgres_text_rank'
    assert result['text_search_rank'] > 0
    assert result['candidates_evaluated'] == 2
    assert result['top_candidates'][0]['memory_id'] == best.id


def test_native_empty_and_irrelevant(pg_session):
    pg_session.add(memory())
    pg_session.flush()
    for query, category in [('Router packet loss', 'Network Issue'),
                            ('Printer paper jam', 'Network Issue'), ('', None)]:
        result = search_agent().retrieve_memory(query, pg_session, category)
        assert not result['memory_found']
        if query:
            assert result['similarity_score'] is None


def test_native_error_leaves_transaction_usable(pg_session, monkeypatch):
    agent = search_agent()
    def fail_query(*_args, **_kwargs):
        pg_session.execute(text('SELECT 1 / 0'))
    monkeypatch.setattr(agent, '_retrieve_text_memory', fail_query)
    result = agent.retrieve_text_memory('Printer paper jam', pg_session)
    assert not result['memory_found']
    assert 'unavailable' in result['reason']
    assert pg_session.scalar(text('SELECT 1')) == 1


def test_native_match_requires_human_review(pg_session):
    pg_session.add(memory())
    pg_session.flush()
    meko = SimpleNamespace(settings=SimpleNamespace(configured=False))
    pipeline = MEMORAOrchestrator(
        SimpleNamespace(analyze_ticket=lambda **_: {'category': 'Hardware Issue'}),
        search_agent(), SolutionAgent(), VerificationAgent(), meko_client=meko,
    )
    result = pipeline.process_ticket('Printer paper jam', 'Paper stuck in tray', 'Hardware Issue', pg_session)
    assert result['memory_found']
    assert result['similarity_score'] is None
    assert result['text_search_rank'] > 0
    assert not result['verification']['verified']
    assert result['solution_details']['requires_investigation']


def test_native_manual_search_uses_text_rank(pg_session, monkeypatch):
    import main

    monkeypatch.setattr(main, 'meko_settings', SimpleNamespace(configured=False))
    monkeypatch.setattr(main, 'EMBEDDINGS_ENABLED', False)
    pg_session.add_all([memory(), memory(verified=False), memory(solution='  ')])
    pg_session.flush()
    results = main.search_memories('Printer paper jam', limit=5, db=pg_session, _user=None)
    assert len(results) == 1
    assert results[0]['source'] == 'postgres_fallback'
    assert results[0]['similarity_score'] is None
    assert results[0]['similarity_score_kind'] == 'postgres_text_rank'
    assert results[0]['text_search_rank'] > 0


def test_native_query_timing(pg_session):
    rows = [dict(title=f'Laptop battery charging issue {i}',
                 problem_pattern='Battery charge drains during use',
                 category='Hardware Issue', solution='Check the power adapter.', verified=True)
            for i in range(10000)]
    pg_session.execute(insert(CollectiveMemory), rows)
    pg_session.add(memory())
    pg_session.flush()
    agent = search_agent()
    durations = []
    for _ in range(5):
        start = time.perf_counter()
        result = agent.retrieve_text_memory('Printer paper jam', pg_session, 'Hardware Issue')
        durations.append((time.perf_counter() - start) * 1000)
        assert result['memory_found']
    version = pg_session.scalar(text('SELECT version()'))
    print(f'\nPostgreSQL: {version}\nRows: 10001; search ms: '
          f'{[round(x, 2) for x in durations]}; median: {statistics.median(durations):.2f}')


def test_concurrent_approvals_reuse_one_memory(pg_engine, monkeypatch):
    import main
    from models import MemoryAudit, MekoMemoryOutbox, Ticket, User

    monkeypatch.setattr(main, 'generate_embedding', lambda _: None)
    monkeypatch.setattr(main, 'log_security_event', lambda **_: None)
    with Session(pg_engine) as setup:
        reviewer = User(username='concurrent-reviewer', email='concurrent@example.test',
                        full_name='Reviewer', password_hash='fixture')
        setup.add(reviewer)
        setup.flush()
        tickets = [Ticket(title='Concurrent printer error E101',
                          description='Concurrent printer reports E101', category='Concurrency fixture',
                          created_by=reviewer.id) for _ in range(2)]
        setup.add_all(tickets)
        setup.flush()
        reviewer_id, ticket_ids = reviewer.id, [t.id for t in tickets]
        setup.commit()

    barrier = Barrier(2, timeout=15)
    def approve(ticket_id):
        with Session(pg_engine) as session:
            reviewer = session.get(User, reviewer_id)
            barrier.wait()
            return main.submit_ticket_feedback(ticket_id, main.TicketFeedback(
                action='accepted', solution_text='Check the paper tray.'), session, reviewer)['memory_id']

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(approve, ticket_ids))
    assert ids[0] == ids[1]
    with Session(pg_engine) as check:
        assert check.query(CollectiveMemory).filter_by(category='Concurrency fixture').count() == 1
        assert check.query(Ticket).filter(Ticket.id.in_(ticket_ids), Ticket.matched_memory_id == ids[0]).count() == 2
        assert check.query(MemoryAudit).filter_by(memory_id=ids[0], action='reused').count() == 1
        assert check.query(MekoMemoryOutbox).filter_by(memory_id=ids[0]).count() == 1
