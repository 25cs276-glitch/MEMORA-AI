"""Local lifecycle checks using a stateful, in-process Meko substitute."""

import json
import statistics
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from agents.memory_retrieval_agent import MemoryRetrievalAgent
from agents.orchestrator import MEMORAOrchestrator
from agents.solution_agent import SolutionAgent
from agents.verification_agent import VerificationAgent
from integrations.meko_client import MekoMCPClient, MekoSettings, MekoUnavailable
from integrations.meko_outbox import enqueue_approved_learning, process_one
from models import CollectiveMemory, MekoMemoryOutbox, Ticket, User


class LocalMeko(MekoMCPClient):
    """Exercise the real request builders without opening a network connection."""

    def __init__(self):
        super().__init__(MekoSettings(api_key='local-test-only', enabled=True))
        self.memories = {}
        self.timings = defaultdict(list)
        self.failure = None
        self.add_count = 0

    def call(self, tool_name, arguments):
        start = time.perf_counter()
        try:
            if self.failure == tool_name:
                raise MekoUnavailable('Simulated service failure')
            if tool_name == 'conversation_create':
                return {'conversation_id': '51cafe83-6a1a-4c64-98a7-a943bb331731'}
            if tool_name == 'memory_add':
                self.add_count += 1
                metadata = json.loads(arguments['metadata'])
                identifier = f'meko-local-{self.add_count}'
                self.memories[identifier] = {'id': identifier, 'text': arguments['text'],
                                             'metadata': metadata, 'raw_similarity_score': 0.91}
                return {'memory_id': identifier}
            if tool_name in ('context_search', 'memory_search'):
                query = arguments['query'].casefold()
                hits = [m for m in self.memories.values()
                        if m['metadata']['source_key'].casefold() in query
                        or ('printer' in query and 'printer' in m['text'].casefold())]
                return {'results': hits}
            if tool_name == 'knowledgebase_search':
                return {'results': []}
            raise AssertionError(f'Unexpected test operation: {tool_name}')
        finally:
            self.timings[tool_name].append((time.perf_counter() - start) * 1000)


@pytest.fixture()
def lifecycle(db_session, monkeypatch):
    import main
    monkeypatch.setattr(main, 'generate_embedding', lambda _: None)
    monkeypatch.setattr(main, 'log_security_event', lambda **_: None)
    reviewer = User(username='reviewer', email='reviewer@example.test', full_name='Reviewer', password_hash='fixture')
    db_session.add(reviewer)
    db_session.flush()
    ticket = Ticket(title='Printer paper jam', description='Printer paper stuck in tray',
                    category='Hardware Issue', created_by=reviewer.id)
    db_session.add(ticket)
    db_session.commit()
    return main, reviewer, ticket, LocalMeko()


def test_approved_memory_delivered_and_reused(db_session, lifecycle):
    main, reviewer, ticket, meko = lifecycle
    result = main.submit_ticket_feedback(ticket.id, main.TicketFeedback(
        action='accepted', solution_text='Clear the paper tray.'), db_session, reviewer)
    memory = db_session.get(CollectiveMemory, result['memory_id'])
    assert memory.verified and memory.embedding is None
    row = db_session.query(MekoMemoryOutbox).one()
    assert row.status == 'pending'
    assert process_one(db_session, meko)
    db_session.refresh(row)
    assert row.status == 'succeeded'
    assert row.meko_memory_id in meko.memories
    assert meko.add_count == 1

    agent = MemoryRetrievalAgent(lambda _: None, lambda *_: pytest.fail('Unexpected cosine comparison'))
    pipeline = MEMORAOrchestrator(
        SimpleNamespace(analyze_ticket=lambda **_: {'category': 'Hardware Issue'}),
        agent, SolutionAgent(), VerificationAgent(), meko_client=meko)
    second = pipeline.process_ticket('Printer paper jam', 'Paper stuck in tray', 'Hardware Issue', db_session)
    assert second['memory_source'] == 'meko_memory'
    assert second['meko_memory_id'] == row.meko_memory_id  # identifier returned by the mock
    assert second['suggested_solution'] == memory.solution
    assert second['verification']['verified']
    assert not second['local_fallback_used']
    print('\nMock Meko operation latency (ms):', {
        name: round(statistics.median(values), 3) for name, values in meko.timings.items()})


def test_rejection_does_not_create_or_queue_memory(db_session, lifecycle):
    main, reviewer, ticket, meko = lifecycle
    result = main.submit_ticket_feedback(ticket.id, main.TicketFeedback(
        action='rejected', reason='Needs further investigation'), db_session, reviewer)
    assert not result['verified']
    assert db_session.query(CollectiveMemory).count() == 0
    assert db_session.query(MekoMemoryOutbox).count() == 0
    assert not process_one(db_session, meko)
    assert not meko.memories


def test_duplicate_enqueue_and_delivery_failure(db_session, lifecycle):
    main, reviewer, ticket, meko = lifecycle
    result = main.submit_ticket_feedback(ticket.id, main.TicketFeedback(
        action='accepted', solution_text='Clear the paper tray.'), db_session, reviewer)
    memory = db_session.get(CollectiveMemory, result['memory_id'])
    existing = db_session.query(MekoMemoryOutbox).one()
    duplicate = enqueue_approved_learning(db_session, ticket_id=ticket.id, memory_id=memory.id,
        actor_id=reviewer.id, title=memory.title, problem_pattern=memory.problem_pattern,
        solution=memory.solution, category=memory.category)
    assert duplicate.id == existing.id
    db_session.commit()
    meko.failure = 'memory_add'
    assert process_one(db_session, meko)
    db_session.refresh(existing)
    assert existing.status == 'retry' and not existing.meko_memory_id
    assert db_session.get(CollectiveMemory, memory.id).verified
    assert not meko.memories
    meko.failure = None
    existing.next_attempt_at = None
    db_session.commit()
    assert process_one(db_session, meko)
    db_session.refresh(existing)
    assert existing.status == 'succeeded' and meko.add_count == 1


def test_unavailable_meko_uses_local_text_fallback(db_session):
    db_session.add(CollectiveMemory(title='Printer paper jam', problem_pattern='Printer paper stuck',
        category='Hardware Issue', solution='Clear the paper tray.', verified=True))
    db_session.flush()
    meko = LocalMeko()
    meko.failure = 'context_search'
    agent = MemoryRetrievalAgent(lambda _: None, lambda *_: pytest.fail('Unexpected cosine comparison'))
    pipeline = MEMORAOrchestrator(None, agent, None, None, meko_client=meko)
    result = pipeline._retrieve_primary_then_fallback('Printer paper jam', db_session, 'Hardware Issue')
    assert result['meko_status'] == 'unavailable'
    assert result['memory_source'] == 'postgres_fallback'
    assert result['similarity_score_kind'] == 'postgres_text_rank'
    assert result['similarity_score'] is None


@pytest.mark.parametrize('failure', [TimeoutError, ConnectionError])
def test_transport_failure_is_reported_without_network(monkeypatch, failure):
    import mcp.client.streamable_http as transport

    @asynccontextmanager
    async def unavailable(*_args, **_kwargs):
        raise failure('Simulated transport failure')
        yield  # pragma: no cover

    monkeypatch.setattr(transport, 'streamable_http_client', unavailable)
    client = MekoMCPClient(MekoSettings(api_key='local-test-only', enabled=True))
    with pytest.raises(MekoUnavailable, match=failure.__name__):
        client.context_search('Printer paper jam')


def test_identical_cloud_approvals_reuse_memory(db_session, lifecycle):
    main, reviewer, ticket, _ = lifecycle
    first = main.submit_ticket_feedback(ticket.id, main.TicketFeedback(
        action='accepted', solution_text='Clear the paper tray.'), db_session, reviewer)
    second_ticket = Ticket(title=ticket.title, description=ticket.description,
                           category=ticket.category, created_by=reviewer.id)
    db_session.add(second_ticket)
    db_session.commit()
    second = main.submit_ticket_feedback(second_ticket.id, main.TicketFeedback(
        action='accepted', solution_text='Clear the paper tray.'), db_session, reviewer)
    assert first['memory_id'] == second['memory_id']
    assert db_session.query(MekoMemoryOutbox).count() == 1
