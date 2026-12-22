'''
test_leadership_tasks_history - history view callbacks with stale member references
==============================================================================
'''

# standard
from datetime import datetime

# homegrown
from loutilities.user.model import Interest, User
from members.model import db, LocalInterest, LocalUser, TaskCompletion
from members.views.admin.leadership_tasks_admin import history_formmapping


def _make_interest():
    interest_row = Interest(interest='fsrc', description='FSRC')
    localinterest = LocalInterest(interest_id=None)
    db.session.add_all([interest_row, localinterest])
    db.session.commit()
    localinterest.interest_id = interest_row.id
    db.session.commit()
    return localinterest


def test_history_localuser_name_returns_name_for_known_user(bare_dbapp):
    localinterest = _make_interest()
    user = User(email='jane@example.com', name='Jane Doe', given_name='Jane', active=True,
                fs_uniquifier='u-jane')
    db.session.add(user)
    db.session.commit()
    member = LocalUser(name='Jane Doe', email='jane@example.com', active=True,
                       interest=localinterest, user_id=user.id)
    db.session.add(member)
    db.session.commit()

    tc = TaskCompletion(
        interest_id=localinterest.interest_id,
        user_id=member.id,
        updated_by=member.id,
        completion=datetime(2026, 1, 2, 12, 0, 0),
        update_time=datetime(2026, 1, 2, 12, 0, 0),
    )

    assert history_formmapping['member'](tc) == 'Jane Doe'
    assert history_formmapping['updated_by'](tc) == 'Jane Doe'


def test_history_callbacks_tolerate_deleted_member(bare_dbapp):
    localinterest = _make_interest()
    # task completion rows outlive the localuser row they point to
    tc = TaskCompletion(
        interest_id=localinterest.interest_id,
        user_id=999999,
        updated_by=999999,
        completion=datetime(2026, 1, 2, 12, 0, 0),
        update_time=datetime(2026, 1, 2, 12, 0, 0),
    )

    assert history_formmapping['member'](tc) == '(unknown local user 999999)'
    assert history_formmapping['updated_by'](tc) == '(unknown local user 999999)'


def test_history_callbacks_handle_empty_updated_by(bare_dbapp):
    localinterest = _make_interest()
    tc = TaskCompletion(
        interest_id=localinterest.interest_id,
        user_id=999999,
        updated_by=None,
        completion=datetime(2026, 1, 2, 12, 0, 0),
        update_time=datetime(2026, 1, 2, 12, 0, 0),
    )

    assert history_formmapping['updated_by'](tc) == ''
