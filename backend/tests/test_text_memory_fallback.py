from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from agents.memory_retrieval_agent import MemoryRetrievalAgent
from agents.orchestrator import MEMORAOrchestrator
from integrations.meko_client import MekoUnavailable
from models import CollectiveMemory


def agent():
    return MemoryRetrievalAgent(lambda _: None, lambda *_: pytest.fail('Unexpected cosine comparison'))


def add_memory(db, **overrides):
    values = dict(title='Printer paper jam', problem_pattern='Printer paper stuck in tray',
                  category='Hardware Issue', solution='Clear the paper tray.', verified=True)
    values.update(overrides)
    memory = CollectiveMemory(**values)
    db.add(memory)
    db.flush()
    return memory


class FakeMeko:
    def __init__(self, hit=False, error=False):
        self.settings = SimpleNamespace(configured=True, search_knowledge_base=True)
        self.hit, self.error, self.calls = hit, error, []

    def context_search(self, *args, **kwargs):
        self.calls.append('context')
        if self.error:
            raise MekoUnavailable('timeout')
        if self.hit:
            return {'memory': {'results': [{'id': 'remote', 'solution': 'Approved steps',
                'metadata': {'source': 'MEMORA-AI', 'memora_verified': True,
                             'review_status': 'approved'}}]}}
        return {'memory': {'results': []}}

    def memory_search(self, *args, **kwargs):
        self.calls.append('memory')
        return {'results': []}

    def knowledgebase_search(self, *args, **kwargs):
        self.calls.append('knowledge')
        return {'knowledge_base': {'results': []}}


def orchestrator(meko):
    return MEMORAOrchestrator(None, agent(), None, None, meko_client=meko)


def test_meko_match_skips_local_and_extra_requests(db_session):
    meko = FakeMeko(hit=True)
    result = orchestrator(meko)._retrieve_primary_then_fallback('Printer paper jam', db_session, 'Hardware Issue')
    assert result['memory_source'] == 'meko_memory'
    assert not result['local_fallback_used']
    assert meko.calls == ['context']
    assert 'meko_context_search' in result['retrieval_timings_ms']


@pytest.mark.parametrize('error', [False, True])
def test_meko_no_match_or_timeout_uses_text_fallback(db_session, error):
    memory = add_memory(db_session)
    meko = FakeMeko(error=error)
    result = orchestrator(meko)._retrieve_primary_then_fallback('Printer paper jam', db_session, 'Hardware Issue')
    assert result['memory'].id == memory.id
    assert result['memory_source'] == 'postgres_fallback'
    assert result['similarity_score'] is None
    assert result['similarity_score_kind'] == 'postgres_text_rank'
    assert result['text_search_rank'] > 0
    assert result['meko_status'] == ('unavailable' if error else 'available')
    assert 'postgres_fallback' in result['retrieval_timings_ms']
    assert meko.calls == (['context'] if error else ['context', 'memory', 'knowledge'])


@pytest.mark.parametrize('overrides', [
    {'verified': False}, {'solution': '   '}, {'category': 'Network Issue'},
    {'title': 'Battery failure', 'problem_pattern': 'Power drains rapidly', 'solution': 'Replace battery.'},
])
def test_text_fallback_excludes_unapproved_empty_or_irrelevant(db_session, overrides):
    add_memory(db_session, **overrides)
    result = agent().retrieve_memory('Printer paper jam', db_session, 'Hardware Issue')
    assert result['memory'] is None
    assert not result['memory_found']
    assert result['similarity_score'] is None


def test_no_match_requires_human_investigation(db_session, monkeypatch):
    from agents.solution_agent import SolutionAgent
    monkeypatch.setenv('MEMORA_OLLAMA_ENABLED', 'false')
    result = orchestrator(FakeMeko())._retrieve_primary_then_fallback('Printer paper jam', db_session, 'Hardware Issue')
    solution = SolutionAgent().generate_solution('Printer', 'Paper jam', 'Hardware Issue', retrieved_memory=result['memory'])
    assert solution['requires_investigation']
    assert solution['generation_method'] == 'fallback'


def test_text_rank_never_auto_verifies_a_solution(db_session):
    from agents.solution_agent import SolutionAgent
    from agents.verification_agent import VerificationAgent
    add_memory(db_session)
    pipeline = MEMORAOrchestrator(
        SimpleNamespace(analyze_ticket=lambda **_: {'category': 'Hardware Issue', 'priority': 'Medium'}),
        agent(), SolutionAgent(), VerificationAgent(), meko_client=FakeMeko(),
    )
    result = pipeline.process_ticket('Printer paper jam', 'Paper stuck in tray', 'Hardware Issue', db_session)
    assert result['memory_found']
    assert result['similarity_score'] is None
    assert result['similarity_score_kind'] == 'postgres_text_rank'
    assert result['solution_details']['requires_investigation']
    assert not result['verification']['verified']


def test_direct_and_knowledge_search_errors_still_use_local_memory(db_session):
    class FailingSearches(FakeMeko):
        def memory_search(self, *args, **kwargs):
            raise MekoUnavailable('timeout')

        def knowledgebase_search(self, *args, **kwargs):
            raise MekoUnavailable('unavailable')

    memory = add_memory(db_session)
    result = orchestrator(FailingSearches())._retrieve_primary_then_fallback(
        'Printer paper jam', db_session, 'Hardware Issue')
    assert result['memory'].id == memory.id
    assert result['meko_status'] == 'available'
    assert result['meko_error']
    assert 'meko_memory_search' in result['retrieval_timings_ms']
    assert 'meko_knowledgebase_search' in result['retrieval_timings_ms']


def test_postgres_query_uses_full_text_search(db_session, monkeypatch):
    original_query = db_session.query
    statements = []

    class CaptureQuery:
        def __init__(self, query):
            self.query = query

        def __getattr__(self, name):
            def call(*args, **kwargs):
                if name == 'all':
                    statements.append(str(self.query.statement.compile(dialect=postgresql.dialect())))
                    return []
                self.query = getattr(self.query, name)(*args, **kwargs)
                return self
            return call

    monkeypatch.setattr(db_session, 'get_bind', lambda: SimpleNamespace(dialect=postgresql.dialect()))
    monkeypatch.setattr(db_session, 'query', lambda *args: CaptureQuery(original_query(*args)))
    result = agent().retrieve_text_memory('Printer paper jam', db_session, 'Hardware Issue')
    assert not result['memory_found']
    assert 'to_tsvector' in statements[0]
    assert 'websearch_to_tsquery' in statements[0]
    assert 'ts_rank_cd' in statements[0]


def test_exact_repeated_ticket_reuses_verified_solution_in_cloud_mode(db_session):
    from agents.solution_agent import SolutionAgent
    from agents.verification_agent import VerificationAgent
    memory = add_memory(
        db_session,
        title='Printer paper jam E101',
        problem_pattern='Printer paper stuck in tray with code E101',
        category='Hardware Issue',
        solution='1. Clear the paper tray.\n2. Escalate to Hardware Support.',
    )
    pipeline = MEMORAOrchestrator(
        SimpleNamespace(analyze_ticket=lambda **_: {'category': 'Hardware Issue', 'priority': 'Medium'}),
        agent(), SolutionAgent(), VerificationAgent(), meko_client=FakeMeko(),
    )
    result = pipeline.process_ticket(
        'Printer paper jam E101',
        'Printer paper stuck in tray with code E101',
        'Hardware Issue',
        db_session,
    )
    assert result['memory_found'] is True
    assert result['matched_memory_id'] == memory.id
    assert result['similarity_score'] is None
    assert result['similarity_score_kind'] == 'postgres_exact_match'
    assert result['solution_details']['requires_investigation'] is False
    assert result['verification']['verified'] is True
    assert result['verification']['decision'] == 'recommend_solution'
    assert 'embedding' in result['verification']['reason'].lower()


@pytest.mark.parametrize('mem_kwargs,query', [
    ({'title': 'Printer error E101', 'problem_pattern': 'Printer reports error E101'},
     'Printer error E102. Printer reports error E102'),
    ({'title': 'VPN port 443 blocked', 'problem_pattern': 'Campus VPN cannot reach port 443'},
     'VPN port 8080 blocked. Campus VPN cannot reach port 8080'),
    ({'title': 'HTTP 502 on portal', 'problem_pattern': 'Student portal returns HTTP 502 gateway error'},
     'HTTP 504 on portal. Student portal returns HTTP 504 gateway error'),
    ({'title': 'DNS cache ipconfig /flushdns fails', 'problem_pattern': 'Running ipconfig /flushdns returns permission error'},
     'DNS cache ipconfig /release fails. Running ipconfig /release returns permission error'),
    ({'title': 'Git reset --soft fails', 'problem_pattern': 'Running git reset --soft aborts'},
     'Git reset --hard fails. Running git reset --hard aborts'),
    ({'title': 'Permission chmod -R fails', 'problem_pattern': 'Running chmod -R on folder fails'},
     'Permission chmod -r fails. Running chmod -r on folder fails'),
    ({'title': 'Printer prints blank pages', 'problem_pattern': 'Library printer prints blank sheets'},
     'Printer does not print. Library printer does not print any pages'),
    ({'title': 'Portal login fails after password reset', 'problem_pattern': 'Resets password and login fails'},
     'Portal rejects sign-in during maintenance; password reset does not apply'),
])
def test_lexical_retrieval_never_confuses_numbers_commands_identifiers_or_negations(db_session, mem_kwargs, query):
    add_memory(db_session, **mem_kwargs)
    result = agent().retrieve_memory(query, db_session, 'Hardware Issue')
    assert result['memory'] is None
    assert result['memory_found'] is False
    assert result['similarity_score'] is None


def test_conflicting_exact_memories_are_not_silently_reused(db_session, monkeypatch):
    from agents.solution_agent import SolutionAgent
    from agents.verification_agent import VerificationAgent
    monkeypatch.setenv('MEMORA_OLLAMA_ENABLED', 'false')
    m1 = add_memory(db_session, solution='1. Clear tray.\n2. Escalate.')
    m2 = add_memory(db_session, solution='1. Replace fuser unit.\n2. Escalate.')
    pipeline = MEMORAOrchestrator(
        SimpleNamespace(analyze_ticket=lambda **_: {'category': 'Hardware Issue', 'priority': 'Medium'}),
        agent(), SolutionAgent(), VerificationAgent(), meko_client=FakeMeko(),
    )
    result = pipeline.process_ticket(
        'Printer paper jam',
        'Printer paper stuck in tray',
        'Hardware Issue',
        db_session,
    )
    assert result['memory_found'] is False
    assert result['matched_memory_id'] is None
    assert result['verification']['verified'] is False
    retrieval_run = [r for r in result['agent_runs'] if r['agent_name'] == 'Memory Retrieval Agent'][0]
    assert retrieval_run['details']['conflict_detected'] is True
    assert set(retrieval_run['details']['conflicting_memory_ids']) == {m1.id, m2.id}


def test_embedding_retrieval_preserved_when_embeddings_enabled(db_session):
    from tests.conftest import cosine_sim, deterministic_embedding
    text = 'Campus Wi-Fi keeps disconnecting. Wireless internet drops frequently.'
    mem = add_memory(
        db_session,
        title='Campus Wi-Fi keeps disconnecting',
        problem_pattern='Wireless internet drops frequently.',
        category='Network Issue',
        solution='1. Forget SSID and reconnect.\n2. Escalate to IT.',
        embedding=deterministic_embedding(text),
    )
    emb_agent = MemoryRetrievalAgent(deterministic_embedding, cosine_sim, threshold=0.75)
    result = emb_agent.retrieve_memory('Wi-Fi internet keeps disconnecting', db_session, category='Network Issue')
    assert result['memory_found'] is True
    assert result['memory'].id == mem.id
    assert result['similarity_score'] >= 0.75


def test_lexical_retrieval_ignores_single_generic_device_overlap(db_session):
    add_memory(
        db_session,
        title='Office Printer Not Responding',
        problem_pattern='Windows laptop cannot print to office printer',
        category='Hardware Issue',
        solution='1. Verify printer power and USB connection on the laptop.\n2. Escalate to IT.',
    )
    result = agent().retrieve_memory(
        'External monitor randomly disconnects after waking Windows laptop. '
        'The external monitor disconnects intermittently after waking from sleep.',
        db_session,
        'Hardware Issue',
    )
    assert result['memory_found'] is False
    assert result['memory'] is None
