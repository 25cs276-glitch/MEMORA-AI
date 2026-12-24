import pytest
from fastapi import HTTPException

from duplicate_memory import problem_fingerprint
from models import CollectiveMemory, MemoryAudit, MekoMemoryOutbox, Ticket, User


@pytest.fixture()
def approval(db_session, monkeypatch):
    import main
    monkeypatch.setattr(main, 'generate_embedding', lambda _: None)
    monkeypatch.setattr(main, 'log_security_event', lambda **_: None)
    reviewer = User(username='reviewer', email='reviewer@example.test', full_name='Reviewer', password_hash='fixture')
    db_session.add(reviewer)
    db_session.commit()

    def approve(title='Printer error E101', problem='Printer reports error E101',
                category='Hardware Issue', solution='Check the paper tray.', confirmed=()):
        ticket = Ticket(title=title, description=problem, category=category, created_by=reviewer.id)
        db_session.add(ticket)
        db_session.commit()
        result = main.submit_ticket_feedback(ticket.id, main.TicketFeedback(
            action='accepted', solution_text=solution, confirmed_distinct_memory_ids=list(confirmed)),
            db_session, reviewer)
        return ticket, result

    return approve


def test_exact_duplicate_reuses_memory_and_preserves_history(db_session, approval):
    first, one = approval()
    second, two = approval(title='Printer  error E101', category='hardware issue')
    assert one['memory_id'] == two['memory_id']
    assert two['duplicate_memory'] and two['duplicate_match_kind'] == 'exact_text'
    assert first.matched_memory_id == second.matched_memory_id
    assert db_session.query(CollectiveMemory).count() == 1
    assert db_session.query(MemoryAudit).filter_by(action='reused').count() == 1
    assert db_session.query(MekoMemoryOutbox).count() == 1


@pytest.mark.parametrize('title,problem', [
    ('Printer error E102', 'Printer reports error E102'),
    ('Printer does not print', 'Printer does not print paper'),
])
def test_different_codes_and_negations_require_review_then_create_distinct(db_session, approval, title, problem):
    _, original = approval()
    with pytest.raises(HTTPException) as exc:
        approval(title=title, problem=problem)
    assert exc.value.status_code == 409
    ids = exc.value.detail['memory_ids']
    _, distinct = approval(title=title, problem=problem, confirmed=ids)
    assert distinct['memory_id'] != original['memory_id']


def test_category_is_part_of_identity(db_session, approval):
    _, one = approval()
    _, two = approval(category='Network Issue')
    assert one['memory_id'] != two['memory_id']


def test_conflicting_exact_solution_requires_confirmation(approval, db_session):
    _, original = approval()
    with pytest.raises(HTTPException) as exc:
        approval(solution='Replace the printer.')
    assert exc.value.status_code == 409
    assert exc.value.detail['reason'] == 'exact_problem_with_conflicting_or_multiple_solutions'
    assert db_session.get(CollectiveMemory, original['memory_id']).solution == 'Check the paper tray.'
    _, distinct = approval(solution='Replace the printer.', confirmed=exc.value.detail['memory_ids'])
    assert distinct['memory_id'] != original['memory_id']


def test_multiple_exact_matches_reuse_compatible_solution_after_review(approval, db_session):
    _, first = approval()
    _, second = approval(solution='Replace the printer.', confirmed=[first['memory_id']])
    with pytest.raises(HTTPException) as exc:
        approval()
    assert exc.value.detail['memory_ids'] == [second['memory_id']]
    _, reused = approval(confirmed=[second['memory_id']])
    assert reused['memory_id'] == first['memory_id']
    assert db_session.query(CollectiveMemory).count() == 2


def test_similar_nonidentical_requires_review(approval):
    approval()
    with pytest.raises(HTTPException) as exc:
        approval(title='Printer error while printing', problem='Printer reports error during printing')
    assert exc.value.status_code == 409
    assert exc.value.detail['reason'] == 'similar_problem_requires_review'


def test_fingerprint_preserves_technical_differences():
    fingerprint = lambda title, problem: problem_fingerprint('Hardware', title, problem)
    assert fingerprint('Device A', 'Error E101') != fingerprint('Device A', 'Error E102')
    assert fingerprint('Device A', 'Does print') != fingerprint('Device A', 'Does not print')
    assert fingerprint('Device A', 'Error abc') != fingerprint('Device a', 'Error ABC')


def test_reuse_does_not_redeliver_successful_outbox(db_session, approval):
    from integrations.meko_outbox import process_one
    from tests.test_meko_memory_lifecycle import LocalMeko
    _, first = approval()
    meko = LocalMeko()
    assert process_one(db_session, meko)
    _, second = approval()
    assert first['memory_id'] == second['memory_id']
    assert second['meko_write_status'] == 'succeeded'
    assert not process_one(db_session, meko)
    assert meko.add_count == 1
    assert db_session.query(MekoMemoryOutbox).count() == 1


def test_manual_verified_creation_uses_same_matching(db_session, approval, monkeypatch):
    import main
    _, first = approval()
    reviewer = db_session.query(User).one()
    reviewer.role = 'Reviewer'
    payload = main.MemoryCreate(title='Printer error E101', problem_pattern='Printer reports error E101',
        category='Hardware Issue', solution='Check the paper tray.', verified=True)
    result = main.create_memory(payload, db_session, reviewer)
    assert result['memory_id'] == first['memory_id']
    assert db_session.query(CollectiveMemory).count() == 1
    assert db_session.query(MemoryAudit).filter_by(action='manual_reused').count() == 1
