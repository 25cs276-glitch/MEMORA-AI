from types import SimpleNamespace

import pytest

from models import CollectiveMemory, Ticket, User


def test_manual_search_uses_text_fallback_without_embeddings(db_session, monkeypatch):
    import main
    from integrations.meko_client import MekoUnavailable

    monkeypatch.setattr(main, 'meko_settings', SimpleNamespace(configured=True))
    monkeypatch.setattr(main, 'meko_client', SimpleNamespace(
        context_search=lambda *a, **k: {'results': []},
        memory_search=lambda *a, **k: {'results': []},
    ))
    monkeypatch.setattr(main, 'EMBEDDINGS_ENABLED', False)
    db_session.add_all([
        CollectiveMemory(title='Printer paper jam', problem_pattern='Printer paper stuck',
                         category='Hardware', solution='Clear the paper tray', verified=True),
        CollectiveMemory(title='Printer paper jam', problem_pattern='Printer paper stuck',
                         category='Hardware', solution='Unapproved', verified=False),
        CollectiveMemory(title='Printer paper jam', problem_pattern='Printer paper stuck',
                         category='Hardware', solution=' ', verified=True),
    ])
    db_session.flush()
    results = main.search_memories('Printer paper jam', limit=5, db=db_session, _user=None)
    assert len(results) == 1
    assert results[0]['source'] == 'postgres_fallback'
    assert results[0]['similarity_score_kind'] == 'postgres_text_rank'
    assert results[0]['text_search_rank'] > 0
    assert results[0]['similarity_score'] is None


def test_manual_search_falls_back_on_provider_error(db_session, monkeypatch):
    import main
    from integrations.meko_client import MekoUnavailable

    def unavailable(*args, **kwargs):
        raise MekoUnavailable('Unavailable')

    monkeypatch.setattr(main, 'meko_settings', SimpleNamespace(configured=True))
    monkeypatch.setattr(main, 'meko_client', SimpleNamespace(context_search=unavailable))
    assert main.search_memories('Printer paper jam', limit=5, db=db_session, _user=None) == []


def test_status_discovery_does_not_create_conversations(db_session, monkeypatch):
    import main

    calls = []
    settings = SimpleNamespace(configured=True, promote_approved_memories=False,
                               public_status=lambda: {'configured': True})
    client = SimpleNamespace(discover_tools=lambda: calls.append('discovery') or [
        {'name': 'datapack_describe'}, {'name': 'conversation_create'}])
    monkeypatch.setattr(main, 'meko_settings', settings)
    monkeypatch.setattr(main, 'meko_client', client)
    for _ in range(2):
        result = main.get_meko_integration_status(db_session, None)
        assert result['connection']['discoverable'] is True
        assert result['connection']['connected'] is None
        assert result['connection']['datapack_verified'] is None
    assert calls == ['discovery', 'discovery']


def test_status_discovery_failure_is_not_connected(db_session, monkeypatch):
    import main
    from integrations.meko_client import MekoUnavailable

    def unavailable():
        raise MekoUnavailable('Unavailable')

    settings = SimpleNamespace(configured=True, promote_approved_memories=False,
                               public_status=lambda: {'configured': True})
    monkeypatch.setattr(main, 'meko_settings', settings)
    monkeypatch.setattr(main, 'meko_client', SimpleNamespace(discover_tools=unavailable))
    result = main.get_meko_integration_status(db_session, None)
    assert result['connection']['discoverable'] is False
    assert result['connection']['connected'] is None
    assert result['connection']['datapack_verified'] is None


def test_manual_search_prefers_eligible_meko_result(db_session, monkeypatch):
    import main

    monkeypatch.setattr(main, 'meko_settings', SimpleNamespace(configured=True))
    monkeypatch.setattr(main, 'meko_client', SimpleNamespace(context_search=lambda *a, **k: {}))
    monkeypatch.setattr(main, 'extract_search_hits', lambda *_: [
        {'id': 'fixture', 'verified': True, 'solution': 'Clear tray', 'score': 0.8},
    ])
    results = main.search_memories('Printer paper jam', limit=5, db=db_session, _user=None)
    assert results[0]['id'] == 'meko:fixture'
    assert results[0]['source'] == 'meko_memory'


def test_dashboard_grouped_counts_preserve_structure(db_session):
    import main

    user = User(username='fixture', email='fixture@example.test', full_name='Fixture', password_hash='fixture')
    db_session.add(user)
    db_session.flush()
    db_session.add_all([
        Ticket(title='One', description='One', category='Hardware', priority='High',
               status='open', created_by=user.id),
        Ticket(title='Two', description='Two', category='Hardware', priority='High',
               status='resolved', created_by=user.id),
    ])
    db_session.flush()
    stats = main.get_dashboard_stats(db_session, user)
    assert stats['tickets']['total'] == 2
    assert stats['tickets']['open'] == stats['tickets']['resolved'] == 1
    assert stats['distributions']['categories'] == {'Hardware': 2}
