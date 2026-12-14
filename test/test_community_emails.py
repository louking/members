'''
test_community_emails - test adding accounts to groups when they add an email (#742)
=====================================================================================

syncemails adds an account to the groups on its pending invites, the groups which left
out one of its emails because of a dependency (#750), and the dependent groups it was
removed from, as long as it's in every group those require.
'''

# standard
import logging
from datetime import date, datetime, timedelta, timezone

# pypi
import pytest
from fluent_discourse import DiscourseError

# homegrown
from members import community, community_emails
from members.community import DbTagCommunitySyncManager
from members.community_emails import AlternateEmailCommunitySyncManager
from members.model import db, CommunityGroupLeftOut, CommunityGroupRemoval
from test_community_dependencies import depsetup, CLUB, GROUPIDS, _responses, _patch, _writes, _usernames, \
    _nonquery_writes, _dependency

NEWEMAILSQUERY = 14
QUERYPATH = f'admin.plugins.explorer.queries.{NEWEMAILSQUERY}.run'
COLUMNS = ['user_id', 'username', 'email', 'account_groups', 'invite_id', 'invite_groups']


@pytest.fixture
def emailsetup(depsetup, bareapp):
    bareapp.config['DISCOURSE_API_NEW_EMAILS_QUERY_FSRC'] = NEWEMAILSQUERY
    return depsetup


def _run(monkeypatch, tmp_path, rows, dryrun=False, overrides=None):
    '''run syncemails with the query returning rows, see COLUMNS'''
    responses = _responses()
    responses[QUERYPATH] = lambda body: {'columns': COLUMNS, 'rows': rows, 'result_count': len(rows)}
    for row in rows:
        if row[4]:
            responses[(f'invites.{row[4]}', 'put')] = lambda body: {}
    responses.update(overrides or {})
    fake = _patch(monkeypatch, tmp_path, responses)
    monkeypatch.setattr(community_emails, 'COMMUNITY_LOCKFILE', str(tmp_path / 'lock'))
    return AlternateEmailCommunitySyncManager('fsrc', dryrun=dryrun).import_new(debug=True), fake


def _leftout(localinterest, groupname, email, age=timedelta(0)):
    entry = CommunityGroupLeftOut(interest=localinterest, groupname=groupname, email=email,
                                  updated_at=datetime.now(timezone.utc).replace(tzinfo=None) - age)
    db.session.add(entry)
    db.session.commit()


def _removal(localinterest, groupname, userid, username):
    db.session.add(CommunityGroupRemoval(interest=localinterest, groupname=groupname, requiredgroup=CLUB,
                                         community_user_id=userid, username=username, removed_on=date.today()))
    db.session.commit()


def _deleted_invites(fake):
    return [body['id'] for body in _writes(fake, 'invites.json', 'delete')]


# ----------------------------------------------------------------------
# pending invites
# ----------------------------------------------------------------------

def test_no_accounts_makes_one_call(emailsetup, monkeypatch, tmp_path):
    results, fake = _run(monkeypatch, tmp_path, [])

    assert results == {}
    assert [c[0] for c in fake._calls] == [QUERYPATH]


def test_account_with_nothing_to_add_makes_one_call(emailsetup, monkeypatch, tmp_path):
    '''e.g., a new signup, which the query returns for a day'''
    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alice@example.com', CLUB, None, None]])

    assert results == {}
    assert [c[0] for c in fake._calls] == [QUERYPATH]


def test_invited_groups_added_and_invite_deleted(emailsetup, monkeypatch, tmp_path):
    results, fake = _run(monkeypatch, tmp_path, [
        [42, 'alice', 'alice@example.com', None, None, None],
        [42, 'alice', 'alt@example.com', None, 300, f'{CLUB},social'],
    ])

    assert results == {'alice': [CLUB, 'social']}
    assert _usernames(fake, CLUB, 'put') == {'alice'}
    assert _usernames(fake, 'social', 'put') == {'alice'}
    assert _deleted_invites(fake) == [300]


def test_invite_deleted_when_account_already_in_its_groups(emailsetup, monkeypatch, tmp_path):
    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alt@example.com', CLUB, 300, CLUB]])

    assert results == {}
    assert _usernames(fake, CLUB, 'put') == set()
    assert _deleted_invites(fake) == [300]


def test_failed_add_keeps_invite(emailsetup, monkeypatch, tmp_path, caplog):
    '''the next run tries again'''
    def fail(body):
        raise DiscourseError('500')

    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alt@example.com', None, 300, f'{CLUB},social']],
                         overrides={(f'groups.{GROUPIDS[CLUB]}.members.json', 'put'): fail})

    assert results == {'alice': ['social']}
    assert _deleted_invites(fake) == []
    assert [b['group_ids'] for b in _writes(fake, 'invites.300', 'put')] == [str(GROUPIDS[CLUB])]
    assert 'error adding users to group club-members' in caplog.text


def test_invited_dependent_group_needs_required_group(emailsetup, monkeypatch, tmp_path):
    '''an invite to a dependent group alone doesn't add the account to it'''
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])

    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alt@example.com', None, 300, 'train-x']])

    assert results == {}
    assert _nonquery_writes(fake) == []


def test_required_group_added_before_dependent_group(emailsetup, monkeypatch, tmp_path):
    '''club-members sorts before social, but waits for it'''
    _dependency(emailsetup['localinterest'], 'social', [CLUB])
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])

    results, fake = _run(monkeypatch, tmp_path, [
        [42, 'alice', 'alt@example.com', None, 300, f'{CLUB},social,train-x']])

    assert results == {'alice': ['social', CLUB, 'train-x']}
    assert _deleted_invites(fake) == [300]


def test_dependent_group_not_added_when_required_add_fails(emailsetup, monkeypatch, tmp_path):
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])

    def fail(body):
        raise DiscourseError('500')

    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alt@example.com', None, 300, f'{CLUB},train-x']],
                         overrides={(f'groups.{GROUPIDS[CLUB]}.members.json', 'put'): fail})

    assert results == {}
    assert _usernames(fake, 'train-x', 'put') == set()
    assert _deleted_invites(fake) == []


# ----------------------------------------------------------------------
# left out emails and removals
# ----------------------------------------------------------------------

def test_leader_adds_tagged_address(emailsetup, monkeypatch, tmp_path):
    '''signed up with the membership email, then added the address their tag uses'''
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    _leftout(emailsetup['localinterest'], 'train-x', 'alice@club.example.com')
    _leftout(emailsetup['localinterest'], 'train-x', 'bob@club.example.com')

    results, fake = _run(monkeypatch, tmp_path, [
        [42, 'alice', 'alice@club.example.com', CLUB, None, None],
        [42, 'alice', 'alice@example.com', CLUB, None, None],
    ])

    assert results == {'alice': ['train-x']}
    assert _usernames(fake, 'train-x', 'put') == {'alice'}
    assert [entry.email for entry in CommunityGroupLeftOut.query.all()] == ['bob@club.example.com']


def test_leader_adds_membership_address(emailsetup, monkeypatch, tmp_path):
    '''signed up with the address their tag uses, then added the membership email'''
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    _leftout(emailsetup['localinterest'], 'train-x', 'alice@club.example.com')

    results, fake = _run(monkeypatch, tmp_path, [
        [42, 'alice', 'alice@club.example.com', None, None, None],
        [42, 'alice', 'alice@example.com', None, 300, CLUB],
    ])

    assert results == {'alice': [CLUB, 'train-x']}
    assert _deleted_invites(fake) == [300]
    assert CommunityGroupLeftOut.query.count() == 0


def test_left_out_email_still_not_in_required_group(emailsetup, monkeypatch, tmp_path, caplog):
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    _leftout(emailsetup['localinterest'], 'train-x', 'alice@club.example.com')

    with caplog.at_level(logging.INFO):
        results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alice@club.example.com', None, None, None]])

    assert results == {}
    assert _nonquery_writes(fake) == []
    assert CommunityGroupLeftOut.query.count() == 1
    assert 'train-x: alice left out, not in club-members' in caplog.text


def test_old_left_out_entry_ignored(emailsetup, monkeypatch, tmp_path):
    '''the group's sync no longer runs'''
    _leftout(emailsetup['localinterest'], 'train-x', 'alice@club.example.com', age=timedelta(days=2))

    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alice@club.example.com', CLUB, None, None]])

    assert results == {}
    assert _nonquery_writes(fake) == []


def test_removed_account_restored(emailsetup, monkeypatch, tmp_path):
    _dependency(emailsetup['localinterest'], CLUB, ['other'])
    _removal(emailsetup['localinterest'], 'other', 42, 'alice')
    _removal(emailsetup['localinterest'], 'other', 43, 'bob')

    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alt@example.com', None, 300, CLUB]])

    assert results == {'alice': [CLUB, 'other']}
    assert [removal.username for removal in CommunityGroupRemoval.query.all()] == ['bob']


# ----------------------------------------------------------------------
# dry run and failures
# ----------------------------------------------------------------------

def test_dry_run_makes_no_changes(emailsetup, monkeypatch, tmp_path, capsys):
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    _leftout(emailsetup['localinterest'], 'train-x', 'alice@club.example.com')

    results, fake = _run(monkeypatch, tmp_path, [
        [42, 'alice', 'alice@club.example.com', None, None, None],
        [42, 'alice', 'alice@example.com', None, 300, CLUB],
    ], dryrun=True)

    out = capsys.readouterr().out
    assert results == {'alice': [CLUB, 'train-x']}
    assert _nonquery_writes(fake) == []
    assert CommunityGroupLeftOut.query.count() == 1
    assert "[DRY RUN] club-members: add users ['alice']" in out
    assert "[DRY RUN] train-x: add users ['alice']" in out
    assert '[DRY RUN] alice: delete invite 300 for alice@example.com' in out


def test_query_failure_logged_not_raised(emailsetup, monkeypatch, tmp_path, caplog):
    def fail(body):
        raise DiscourseError('502')

    results, fake = _run(monkeypatch, tmp_path, [], overrides={QUERYPATH: fail})
    assert results is None
    assert 'new emails query 14 failed: 502' in caplog.text

    with pytest.raises(DiscourseError):
        _run(monkeypatch, tmp_path, [], dryrun=True, overrides={QUERYPATH: fail})


def test_query_not_configured(depsetup, monkeypatch, tmp_path):
    with pytest.raises(ValueError, match='DISCOURSE_API_NEW_EMAILS_QUERY_FSRC'):
        _run(monkeypatch, tmp_path, [])


def test_unknown_group_skipped(emailsetup, monkeypatch, tmp_path, caplog):
    '''e.g., the group was renamed since the address was left out'''
    _leftout(emailsetup['localinterest'], 'gone', 'alice@club.example.com')

    results, fake = _run(monkeypatch, tmp_path, [[42, 'alice', 'alice@club.example.com', None, 300, CLUB]])

    assert results == {'alice': [CLUB]}
    assert 'community group gone not found' in caplog.text


# ----------------------------------------------------------------------
# the full sync saves who it left out
# ----------------------------------------------------------------------

def _tag_sync(monkeypatch, tmp_path, dryrun=False):
    _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['alice@example.com', 42], ['bob@example.com', 43]],
        users={42: {'id': 42, 'username': 'alice'}, 43: {'id': 43, 'username': 'bob'}},
        members={CLUB: [42]}))
    DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True, dryrun=dryrun).import_group()


def test_full_sync_replaces_left_out_entries(emailsetup, monkeypatch, tmp_path):
    '''bob's account isn't in the required group, and carol has no account or invite'''
    dependency = _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    emailsetup['maketag'](['alice@example.com', 'bob@example.com', 'carol@example.com'])
    _leftout(emailsetup['localinterest'], 'train-x', 'bob@example.com', age=timedelta(hours=5))
    _leftout(emailsetup['localinterest'], 'train-x', 'untagged@example.com')
    _leftout(emailsetup['localinterest'], 'other', 'untagged@example.com')

    _tag_sync(monkeypatch, tmp_path)

    entries = {(entry.groupname, entry.email): entry for entry in CommunityGroupLeftOut.query.all()}
    assert set(entries) == {('train-x', 'bob@example.com'), ('train-x', 'carol@example.com'),
                            ('other', 'untagged@example.com')}
    age = datetime.now(timezone.utc).replace(tzinfo=None) - entries[('train-x', 'bob@example.com')].updated_at
    assert age < timedelta(hours=1)

    # with no dependency nobody is left out
    db.session.delete(dependency)
    db.session.commit()
    _tag_sync(monkeypatch, tmp_path)
    assert [entry.groupname for entry in CommunityGroupLeftOut.query.all()] == ['other']


def test_full_sync_dry_run_leaves_entries_alone(emailsetup, monkeypatch, tmp_path):
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    emailsetup['maketag'](['bob@example.com'])

    _tag_sync(monkeypatch, tmp_path, dryrun=True)

    assert CommunityGroupLeftOut.query.count() == 0


def test_incremental_sync_keeps_other_entries(emailsetup, monkeypatch, tmp_path):
    '''an incremental sync only sees new people, so it doesn't replace the rest'''
    _dependency(emailsetup['localinterest'], CLUB, ['train-x'])
    tag = emailsetup['maketag'](['bob@example.com'])
    _leftout(emailsetup['localinterest'], 'train-x', 'earlier@example.com')
    _patch(monkeypatch, tmp_path, _responses())

    mgr = DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True)
    mgr._start_new_import({'bob@example.com'})
    counts = {'added': 0, 'invited': 0, 'unchanged': 0, 'excluded': 0}
    mgr._add_new_users(tag.users, counts)

    assert counts['excluded'] == 1
    assert {entry.email for entry in CommunityGroupLeftOut.query.all()} == {'bob@example.com', 'earlier@example.com'}
