'''
test_community_dependencies - test community group dependencies (#750)
======================================================================

A dependent group's members must also be in its required group, e.g., club-members,
or be invited to it. The dependent group's sync leaves everyone else out, and the
required group's full sync removes them from the dependent group.
'''

# standard
import logging
from datetime import date, datetime, timedelta, timezone

# pypi
import pytest
from flask import g, request
from fluent_discourse import DiscourseError

# homegrown
from members import community, community_races
from members.community import DbTagCommunitySyncManager
from members.community_races import sync_programs, sync_new_registrants
from members.model import db, LocalInterest, LocalUser, Tag, CommunityGroupDependency, CommunityGroupDependent, \
    CommunityGroupRemoval
from members.views.admin import superadmin
from members.views.admin.superadmin import communitygroupdependency_validate, communitygroupremoval_validate, community_group_names, \
    _dependent_names, DependentGroupsPicker
from loutilities.user.model import Interest
from fakediscourse import FakeDiscourse
from test_community_trainingprograms import programsetup, FakeRaceRsu, _participant, _open_events, \
    _fresh_state, _reload_state, _member, GROUP as PROGRAMGROUP, GROUPID as PROGRAMGROUPID


CLUB = 'club-members'
INVITE_COLUMNS = ['id', 'email', 'deleted_at', 'invalidated_at', 'redemption_count', 'expires_at']
GROUPIDS = {CLUB: 3, 'train-x': 17, 'other': 9, 'social': 20, PROGRAMGROUP: PROGRAMGROUPID}
GROUPMEMBERSQUERY = 13


def _responses(email_rows=(), invite_rows=(), invitegroup_rows=(), users=None, members=None):
    '''FakeDiscourse responses for several groups

    :param email_rows: [email, user_id] rows for the email lookup query
    :param invite_rows: invite query rows, see INVITE_COLUMNS
    :param invitegroup_rows: [invite_id, group_id] rows
    :param users: dict of user id -> admin user record, for the user list and lookups
    :param members: dict of group name -> user ids in the group
    '''
    users = users or {}
    members = members or {}
    groupnames = {groupid: name for name, groupid in GROUPIDS.items()}

    def group_members_query(body):
        ids = members.get(groupnames[int(body['params']['group_id'])], [])
        return {'columns': ['user_id'], 'rows': [[i] for i in ids], 'result_count': len(ids)}

    responses = {
        'admin.users.json': lambda params: list(users.values()) if params['page'] == 1 else [],
        # an empty page past the last one, like Discourse
        'groups.json': lambda params: {'groups': [{'id': i, 'name': n} for n, i in GROUPIDS.items()]
                                       if not params.get('page') else []},
        'admin.plugins.explorer.queries.10.run': lambda body: {'columns': INVITE_COLUMNS, 'rows': list(invite_rows),
                                                                'result_count': len(invite_rows)},
        'admin.plugins.explorer.queries.11.run': lambda body: {'columns': ['invite_id', 'group_id'],
                                                                'rows': [list(r) for r in invitegroup_rows],
                                                                'result_count': len(invitegroup_rows)},
        'admin.plugins.explorer.queries.12.run': lambda body: {'columns': ['email', 'user_id'],
                                                                'rows': list(email_rows),
                                                                'result_count': len(email_rows)},
        f'admin.plugins.explorer.queries.{GROUPMEMBERSQUERY}.run': group_members_query,
        'invites.json': lambda body: {},
    }
    for name, groupid in GROUPIDS.items():
        ids = members.get(name, [])
        responses[f'groups.{name}.members.json'] = (
            lambda params, ids=ids: {'members': [{'id': i} for i in ids], 'meta': {'total': len(ids), 'limit': 50}})
        responses[(f'groups.{groupid}.members.json', 'put')] = lambda body: {}
        responses[(f'groups.{groupid}.members.json', 'delete')] = lambda body: {}
    for userid, user in users.items():
        responses[f'admin.users.{userid}.json'] = user
    for row in invite_rows:
        responses[(f'invites.{row[0]}', 'put')] = lambda body: {}
    return responses


def _patch(monkeypatch, tmp_path, responses, rsu=None):
    fake = FakeDiscourse(responses)
    monkeypatch.setattr(community, 'make_discourse_client', lambda interest: fake)
    monkeypatch.setattr(community, 'COMMUNITY_LOCKFILE', str(tmp_path / 'lock'))
    monkeypatch.setattr(community_races, 'COMMUNITY_LOCKFILE', str(tmp_path / 'lock'))
    if rsu is not None:
        monkeypatch.setattr(community_races, 'make_runsignup_fluent_client', lambda: rsu)
    return fake


def _writes(fake, path, method):
    return [c[2] for c in fake._calls if c[0] == path and c[1] == method]


def _usernames(fake, group, method):
    '''usernames sent in group member adds (put) or removes (delete), as a set'''
    names = set()
    for body in _writes(fake, f'groups.{GROUPIDS[group]}.members.json', method):
        names |= set(body['usernames'].split(','))
    return names


def _nonquery_writes(fake):
    return [c for c in fake._calls if c[1] in ('put', 'post', 'delete') and not c[0].endswith('.run')]


def _dependency(localinterest, required, dependents):
    dependency = CommunityGroupDependency(interest=localinterest, requiredgroup=required,
                                          dependents=[CommunityGroupDependent(groupname=d) for d in dependents])
    db.session.add(dependency)
    db.session.commit()
    return dependency


@pytest.fixture
def depsetup(bare_dbapp, bareapp):
    '''an interest, and a function to make tag 'board' with users of the given emails'''
    interest_row = Interest(interest='fsrc', description='FSRC')
    localinterest = LocalInterest(interest_id=None)
    db.session.add_all([interest_row, localinterest])
    db.session.commit()
    localinterest.interest_id = interest_row.id
    db.session.commit()
    bareapp.config['DISCOURSE_API_INVITES_QUERY_FSRC'] = 10
    bareapp.config['DISCOURSE_API_INVITE_GROUPS_QUERY_FSRC'] = 11
    bareapp.config['DISCOURSE_API_USER_EMAIL_QUERY_FSRC'] = 12
    bareapp.config['DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC'] = GROUPMEMBERSQUERY

    def maketag(emails):
        tag = Tag(tag='board', description='board members', interest=localinterest)
        for email in emails:
            user = LocalUser(name=email.split('@')[0], email=email, active=True, interest=localinterest)
            tag.users.append(user)
            db.session.add(user)
        db.session.add(tag)
        db.session.commit()
        return tag

    return {'localinterest': localinterest, 'maketag': maketag}


# ----------------------------------------------------------------------
# dependencies
# ----------------------------------------------------------------------

def test_load_dependencies(depsetup, monkeypatch, tmp_path):
    '''a group under two required groups requires both; a required group knows its dependents'''
    _dependency(depsetup['localinterest'], CLUB, ['train-x', 'other'])
    _dependency(depsetup['localinterest'], 'social', ['train-x'])
    _patch(monkeypatch, tmp_path, _responses())

    dependent = DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True)
    dependent._load_dependencies()
    required = DbTagCommunitySyncManager('fsrc', 'board', CLUB, skipemail=True)
    required._load_dependencies()

    assert dependent.required_groups == [CLUB, 'social']
    assert dependent.dependent_groups == []
    assert required.required_groups == []
    assert required.dependent_groups == ['other', 'train-x']


def test_no_dependencies_makes_no_group_member_queries(depsetup, monkeypatch, tmp_path):
    '''with an empty table a sync works as before'''
    depsetup['maketag'](['alice@example.com'])
    fake = _patch(monkeypatch, tmp_path, _responses(email_rows=[['alice@example.com', 42]],
                                                    users={42: {'id': 42, 'username': 'alice'}}))

    DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True).import_group()

    assert _usernames(fake, 'train-x', 'put') == {'alice'}
    assert not [c for c in fake._calls if c[0] == f'admin.plugins.explorer.queries.{GROUPMEMBERSQUERY}.run']


def test_group_id_stops_on_a_repeated_page(depsetup, monkeypatch, tmp_path):
    '''if the group list ignored page, an unknown group fails instead of looping'''
    responses = _responses()
    responses['groups.json'] = lambda params: {'groups': [{'id': 17, 'name': 'train-x'}]}
    fake = _patch(monkeypatch, tmp_path, responses)
    mgr = DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True)

    assert mgr._group_id('train-x') == 17
    with pytest.raises(ValueError):
        mgr._group_id('missing')
    assert len([c for c in fake._calls if c[0] == 'groups.json']) == 2


# ----------------------------------------------------------------------
# dependent group's full sync leaves out people not in the required group
# ----------------------------------------------------------------------

def _dependent_sync(depsetup, monkeypatch, tmp_path, dryrun=False):
    '''synctag board -> train-x, which requires club-members

    alice (account 42, in club-members) is added. bob (account 43, in train-x, not in
    club-members) is removed. carol (no account, invite 300 to club-members) gets
    train-x added to her invite. dave (no account, no invite) isn't invited. erin
    (account 44 in club-members, tagged with a secondary email) is added.
    '''
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    depsetup['maketag'](['alice@example.com', 'bob@example.com', 'carol@example.com', 'dave@example.com',
                         'erin.alt@example.com'])
    users = {42: {'id': 42, 'username': 'alice'}, 43: {'id': 43, 'username': 'bob'},
             44: {'id': 44, 'username': 'erin'}}
    fake = _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['alice@example.com', 42], ['bob@example.com', 43], ['erin@example.com', 44],
                    ['erin.alt@example.com', 44]],
        invite_rows=[[300, 'carol@example.com', None, None, 0, None]],
        invitegroup_rows=[[300, GROUPIDS[CLUB]]],
        users=users,
        members={CLUB: [42, 44], 'train-x': [43]}))

    # debug, since a normal run's logger level (see SyncManager.set_logging()) drops INFO
    DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True, dryrun=dryrun).import_group(debug=True)
    return fake


def test_dependent_sync_leaves_out_people_not_in_required_group(depsetup, monkeypatch, tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        fake = _dependent_sync(depsetup, monkeypatch, tmp_path)

    assert _usernames(fake, 'train-x', 'put') == {'alice', 'erin'}
    assert _usernames(fake, 'train-x', 'delete') == {'bob'}
    assert [b['group_ids'] for b in _writes(fake, 'invites.300', 'put')] == ['3,17']
    assert _writes(fake, 'invites.json', 'post') == []
    assert 'train-x: bob@example.com left out, not in club-members' in caplog.text
    assert 'train-x: dave@example.com left out, not in club-members' in caplog.text


def test_dependent_sync_dry_run(depsetup, monkeypatch, tmp_path, capsys):
    fake = _dependent_sync(depsetup, monkeypatch, tmp_path, dryrun=True)

    out = capsys.readouterr().out
    assert _nonquery_writes(fake) == []
    assert '[DRY RUN] train-x: leave out bob@example.com, not in club-members' in out
    assert '[DRY RUN] train-x: leave out dave@example.com, not in club-members' in out
    assert "[DRY RUN] train-x: remove users ['bob']" in out
    assert "[DRY RUN] train-x: add users ['alice', 'erin']" in out
    assert '[DRY RUN] train-x: update invite 300 for carol@example.com: group_ids 3,17' in out


def test_dependent_group_requires_both_required_groups(depsetup, monkeypatch, tmp_path):
    '''a group under two required groups keeps only people in both'''
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _dependency(depsetup['localinterest'], 'social', ['train-x'])
    depsetup['maketag'](['alice@example.com', 'bob@example.com'])
    users = {42: {'id': 42, 'username': 'alice'}, 43: {'id': 43, 'username': 'bob'}}
    fake = _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['alice@example.com', 42], ['bob@example.com', 43]], users=users,
        members={CLUB: [42, 43], 'social': [42]}))

    DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True).import_group()

    assert _usernames(fake, 'train-x', 'put') == {'alice'}


# ----------------------------------------------------------------------
# required group's full sync cleans up its dependent groups
# ----------------------------------------------------------------------

def _required_sync(depsetup, monkeypatch, tmp_path, dryrun=False, dependents=('train-x', 'other')):
    '''synctag board -> club-members, which train-x and other depend on

    club-members has alice (42) and bob (43); the tag has alice, frank (45) and jo (no
    account, invite 302 to club-members and train-x). bob is removed from club-members
    and frank added.

    train-x has alice, bob and gus (46, never in club-members): bob and gus are
    removed. other has frank, who was just added to club-members: kept.

    Invites: 301 (hank, train-x only) is deleted. 302 (jo, still invited to
    club-members) is kept. 303 (ivy, train-x and social) loses train-x. 304 (kim,
    club-members and train-x, not tagged) loses club-members in this run, then is
    deleted.
    '''
    _dependency(depsetup['localinterest'], CLUB, list(dependents))
    depsetup['maketag'](['alice@example.com', 'frank@example.com', 'jo@example.com'])
    users = {42: {'id': 42, 'username': 'alice'}, 43: {'id': 43, 'username': 'bob'},
             45: {'id': 45, 'username': 'frank'}, 46: {'id': 46, 'username': 'gus'}}
    club, trainx, social = GROUPIDS[CLUB], GROUPIDS['train-x'], GROUPIDS['social']
    fake = _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['alice@example.com', 42], ['bob@example.com', 43], ['frank@example.com', 45],
                    ['gus@example.com', 46]],
        invite_rows=[[301, 'hank@example.com', None, None, 0, None], [302, 'jo@example.com', None, None, 0, None],
                     [303, 'ivy@example.com', None, None, 0, None], [304, 'kim@example.com', None, None, 0, None]],
        invitegroup_rows=[[301, trainx], [302, club], [302, trainx], [303, trainx], [303, social],
                          [304, club], [304, trainx]],
        users=users,
        members={CLUB: [42, 43], 'train-x': [42, 43, 46], 'other': [45]}))

    DbTagCommunitySyncManager('fsrc', 'board', CLUB, skipemail=True, dryrun=dryrun).import_group(debug=True)
    return fake


def test_required_sync_cleans_up_dependent_groups(depsetup, monkeypatch, tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        fake = _required_sync(depsetup, monkeypatch, tmp_path)

    # the club sync's own changes
    assert _usernames(fake, CLUB, 'put') == {'frank'}
    assert _usernames(fake, CLUB, 'delete') == {'bob'}
    # cleanup of the dependent groups
    assert _usernames(fake, 'train-x', 'delete') == {'bob', 'gus'}
    assert _usernames(fake, 'train-x', 'put') == set()
    assert _writes(fake, f'groups.{GROUPIDS["other"]}.members.json', 'delete') == []
    assert sorted(b['id'] for b in _writes(fake, 'invites.json', 'delete')) == [301, 304]
    assert [b['group_ids'] for b in _writes(fake, 'invites.303', 'put')] == ['20']
    assert [b['group_ids'] for b in _writes(fake, 'invites.304', 'put')] == ['17']
    assert _writes(fake, 'invites.302', 'put') == []
    assert 'removing gus from train-x, not in club-members' in caplog.text
    assert 'removing train-x from the invite for hank@example.com, not invited to club-members' in caplog.text


def test_required_sync_cleanup_dry_run(depsetup, monkeypatch, tmp_path, capsys):
    '''a dry run reports the cleanup the real run makes'''
    fake = _required_sync(depsetup, monkeypatch, tmp_path, dryrun=True)

    out = capsys.readouterr().out
    assert _nonquery_writes(fake) == []
    assert "[DRY RUN] train-x: remove users ['bob', 'gus']" in out
    assert '[DRY RUN] train-x: delete invite 301 for hank@example.com' in out
    assert '[DRY RUN] train-x: update invite 303 for ivy@example.com: group_ids 20' in out
    assert '[DRY RUN] club-members: update invite 304 for kim@example.com: group_ids 17' in out
    assert '[DRY RUN] train-x: delete invite 304 for kim@example.com' in out
    assert 'other:' not in out


def test_required_sync_unknown_dependent_group_logged(depsetup, monkeypatch, tmp_path, caplog):
    '''a dependent group missing from the FSRC Community is logged; the rest still runs'''
    with caplog.at_level(logging.ERROR):
        fake = _required_sync(depsetup, monkeypatch, tmp_path, dependents=('missing', 'train-x'))

    assert 'missing not checked against club-members' in caplog.text
    assert _usernames(fake, CLUB, 'delete') == {'bob'}
    assert _usernames(fake, 'train-x', 'delete') == {'bob', 'gus'}


# ----------------------------------------------------------------------
# people removed from a dependent group are added back when they qualify again
# ----------------------------------------------------------------------

ALICE = {'id': 42, 'username': 'alice'}
GUS = {'id': 46, 'username': 'gus'}


def _removal(localinterest, groupname='train-x', userid=46, username='gus', days=10, required=CLUB):
    removal = CommunityGroupRemoval(interest=localinterest, groupname=groupname, requiredgroup=required,
                                    community_user_id=userid, username=username,
                                    removed_on=date.today() - timedelta(days=days))
    db.session.add(removal)
    db.session.commit()
    return removal


def _removals():
    return sorted((r.groupname, r.username, r.requiredgroup, r.removed_on) for r in CommunityGroupRemoval.query.all())


def _failing(message):
    def fail(body):
        raise DiscourseError(message)
    return fail


def _club_sync(depsetup, monkeypatch, tmp_path, tagged, members, dryrun=False, responses=None):
    '''synctag board -> club-members, with the given people tagged and group members'''
    if not Tag.query.count():
        depsetup['maketag']([f'{name}@example.com' for name in tagged])
    allresponses = _responses(email_rows=[['alice@example.com', 42], ['gus@example.com', 46]],
                              users={42: ALICE, 46: GUS}, members=members)
    allresponses.update(responses or {})
    fake = _patch(monkeypatch, tmp_path, allresponses)
    DbTagCommunitySyncManager('fsrc', 'board', CLUB, skipemail=True, dryrun=dryrun).import_group(debug=True)
    return fake


def test_removal_is_recorded(depsetup, monkeypatch, tmp_path):
    '''only people removed from the dependent groups, not from the required group itself'''
    _required_sync(depsetup, monkeypatch, tmp_path)
    assert _removals() == [('train-x', 'bob', CLUB, date.today()), ('train-x', 'gus', CLUB, date.today())]


def test_removal_dry_run_is_not_recorded(depsetup, monkeypatch, tmp_path):
    _required_sync(depsetup, monkeypatch, tmp_path, dryrun=True)
    assert _removals() == []


def test_failed_removal_is_not_recorded(depsetup, monkeypatch, tmp_path):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _club_sync(depsetup, monkeypatch, tmp_path, ['alice'], {CLUB: [42], 'train-x': [46]},
               responses={(f'groups.{GROUPIDS["train-x"]}.members.json', 'delete'): _failing('no')})
    assert _removals() == []


def test_removed_again_updates_the_record(depsetup, monkeypatch, tmp_path):
    '''added back by hand while still lapsed'''
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'], days=10)
    _club_sync(depsetup, monkeypatch, tmp_path, ['alice'], {CLUB: [42], 'train-x': [46]})
    assert _removals() == [('train-x', 'gus', CLUB, date.today())]


@pytest.mark.parametrize('clubmembers', [[42], [42, 46]], ids=['added by this run', 'already a member'])
def test_restored_when_qualified_again(depsetup, monkeypatch, tmp_path, caplog, clubmembers):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'])
    with caplog.at_level(logging.INFO):
        fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], {CLUB: clubmembers, 'train-x': [42]})
    assert _usernames(fake, 'train-x', 'put') == {'gus'}
    assert _removals() == []
    assert 'added gus back to train-x' in caplog.text


def test_not_restored_while_still_unqualified(depsetup, monkeypatch, tmp_path):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'])
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice'], {CLUB: [42]})
    assert _usernames(fake, 'train-x', 'put') == set()
    assert len(_removals()) == 1


@pytest.mark.parametrize('socialmembers, restored', [([], set()), ([46], {'gus'})])
def test_restore_needs_every_required_group(depsetup, monkeypatch, tmp_path, socialmembers, restored):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _dependency(depsetup['localinterest'], 'social', ['train-x'])
    _removal(depsetup['localinterest'])
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], {CLUB: [42, 46], 'social': socialmembers})
    assert _usernames(fake, 'train-x', 'put') == restored
    assert len(_removals()) == (0 if restored else 1)


def test_restore_dry_run(depsetup, monkeypatch, tmp_path, capsys):
    _dependency(depsetup['localinterest'], CLUB, ['train-x', 'other'])
    _removal(depsetup['localinterest'])
    # too old to restore, and not deleted by a dry run
    _removal(depsetup['localinterest'], groupname='other', days=400)
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], {CLUB: [42, 46]}, dryrun=True)
    out = capsys.readouterr().out
    assert _nonquery_writes(fake) == []
    assert "[DRY RUN] train-x: restore users ['gus']" in out
    assert 'other:' not in out
    assert len(_removals()) == 2


def test_failed_restore_is_tried_again(depsetup, monkeypatch, tmp_path):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'])
    members = {CLUB: [42, 46]}
    _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], members,
               responses={(f'groups.{GROUPIDS["train-x"]}.members.json', 'put'): _failing('no')})
    assert len(_removals()) == 1
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], members)
    assert _usernames(fake, 'train-x', 'put') == {'gus'}
    assert _removals() == []


def test_not_restored_if_required_group_add_failed(depsetup, monkeypatch, tmp_path):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'])
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], {CLUB: [42]},
                      responses={(f'groups.{GROUPIDS[CLUB]}.members.json', 'put'): _failing('no')})
    assert _usernames(fake, 'train-x', 'put') == set()
    assert len(_removals()) == 1


def test_record_deleted_if_already_back(depsetup, monkeypatch, tmp_path):
    '''added back by hand after renewing'''
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'])
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], {CLUB: [42, 46], 'train-x': [46]})
    assert _usernames(fake, 'train-x', 'put') == set()
    assert _removals() == []


def test_stale_records_deleted(depsetup, monkeypatch, tmp_path):
    '''too old, or for a group which no longer depends on another'''
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    _removal(depsetup['localinterest'], days=366)
    _removal(depsetup['localinterest'], groupname='social')
    fake = _club_sync(depsetup, monkeypatch, tmp_path, ['alice', 'gus'], {CLUB: [42, 46]})
    assert _usernames(fake, 'train-x', 'put') == set()
    assert _removals() == []


@pytest.mark.parametrize('dryrun, kept', [(False, ['other']), (True, ['other', 'train-x'])])
def test_dependent_groups_own_sync_deletes_its_records(depsetup, monkeypatch, tmp_path, dryrun, kept):
    _dependency(depsetup['localinterest'], CLUB, ['train-x', 'other'])
    _removal(depsetup['localinterest'])
    _removal(depsetup['localinterest'], groupname='other')
    depsetup['maketag'](['alice@example.com'])
    _patch(monkeypatch, tmp_path, _responses(email_rows=[['alice@example.com', 42]], users={42: ALICE},
                                             members={CLUB: [42]}))
    DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True, dryrun=dryrun).import_group()
    assert [r[0] for r in _removals()] == kept


@pytest.mark.parametrize('action, accepted', [('create', False), ('edit', False), ('remove', True)])
def test_removals_view_only_deletes(action, accepted):
    assert (communitygroupremoval_validate(action, {}) == []) == accepted


# ----------------------------------------------------------------------
# training programs
# ----------------------------------------------------------------------

def _program_config(bareapp):
    bareapp.config['DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC'] = GROUPMEMBERSQUERY


def test_full_syncraces_qualifies_by_matched_account(programsetup, bareapp, monkeypatch, tmp_path):
    '''a registrant whose email is on no account qualifies through the account their
    club membership email is on; one whose matched account isn't in club-members is
    left out'''
    _program_config(bareapp)
    _dependency(programsetup['localinterest'], CLUB, [PROGRAMGROUP])
    _member(programsetup['localinterest'], 'pat.club@example.com', 555)
    _member(programsetup['localinterest'], 'lee.club@example.com', 556, first='Lee')
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'pat.other@example.com', user_id=555),
                                       _participant(1002, 'lee.other@example.com', user_id=556, first='Lee')])
    users = {42: {'id': 42, 'username': 'pat'}, 43: {'id': 43, 'username': 'lee'}}
    fake = _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['pat.club@example.com', 42], ['lee.club@example.com', 43]], users=users,
        members={CLUB: [42]}), rsu=rsu)

    sync_programs('fsrc', skipemail=True)

    assert _usernames(fake, PROGRAMGROUP, 'put') == {'pat'}
    assert _writes(fake, 'invites.json', 'post') == []


def test_incremental_syncraces_leaves_out_new_registrants(programsetup, bareapp, monkeypatch, tmp_path):
    '''alice (account in club-members) is added, carol (invited to club-members) has the
    group added to her invite, bob (account not in club-members) and dave (no account or
    invite) are left out. Account membership comes from the account records, not the
    group members query'''
    _program_config(bareapp)
    _dependency(programsetup['localinterest'], CLUB, [PROGRAMGROUP])
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5))
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'old@example.com'),
                                       _participant(1002, 'alice@example.com'),
                                       _participant(1003, 'bob@example.com', first='Bob'),
                                       _participant(1004, 'carol@example.com', first='Carol'),
                                       _participant(1005, 'dave@example.com', first='Dave')])
    users = {42: {'id': 42, 'username': 'alice', 'groups': [{'id': GROUPIDS[CLUB]}]},
             43: {'id': 43, 'username': 'bob', 'groups': []}}
    fake = _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['alice@example.com', 42], ['bob@example.com', 43]],
        invite_rows=[[300, 'carol@example.com', None, None, 0, None]],
        invitegroup_rows=[[300, GROUPIDS[CLUB]]],
        users=users), rsu=rsu)

    counts = sync_new_registrants('fsrc', skipemail=True)[PROGRAMGROUP]

    assert counts['new'] == 4
    assert counts['added'] == 1 and counts['invited'] == 1 and counts['excluded'] == 2
    assert _usernames(fake, PROGRAMGROUP, 'put') == {'alice'}
    assert [b['group_ids'] for b in _writes(fake, 'invites.300', 'put')] == [f'{GROUPIDS[CLUB]},{PROGRAMGROUPID}']
    assert _writes(fake, 'invites.json', 'post') == []
    assert not [c for c in fake._calls if c[0] == f'admin.plugins.explorer.queries.{GROUPMEMBERSQUERY}.run']


def _registered(registration_id, email, ago, **kwargs):
    '''participant who registered the given timedelta ago'''
    return dict(_participant(registration_id, email, **kwargs),
                registration_date=(datetime.now() - ago).strftime('%m/%d/%Y %H:%M'))


def _retry_setup(programsetup, bareapp, participants):
    _program_config(bareapp)
    _dependency(programsetup['localinterest'], CLUB, [PROGRAMGROUP])
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5),
                 last_checked_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5))
    return FakeRaceRsu(_open_events(), participants)


def test_incremental_syncraces_retries_someone_who_just_joined(programsetup, bareapp, monkeypatch, tmp_path):
    '''bob joined the club and registered, and syncraces-new ran before syncclub-new. The
    next run adds him. alice registered after him and isn't added twice'''
    rsu = _retry_setup(programsetup, bareapp, [_registered(1002, 'bob@example.com', timedelta(minutes=3), first='Bob'),
                                               _registered(1003, 'alice@example.com', timedelta(minutes=2))])
    alice = {'id': 42, 'username': 'alice', 'groups': [{'id': GROUPIDS[CLUB]}]}
    bob = {'id': 43, 'username': 'bob', 'groups': []}
    fake = _patch(monkeypatch, tmp_path, _responses(
        email_rows=[['alice@example.com', 42], ['bob@example.com', 43]], users={42: alice, 43: bob}), rsu=rsu)

    counts = sync_new_registrants('fsrc', skipemail=True)[PROGRAMGROUP]
    assert (counts['added'], counts['excluded'], counts['retry']) == (1, 1, 1)
    assert _usernames(fake, PROGRAMGROUP, 'put') == {'alice'}
    assert _reload_state().last_registration_id == 1001

    # syncclub-new adds bob to club-members
    bob['groups'] = [{'id': GROUPIDS[CLUB]}]
    alice['groups'].append({'id': PROGRAMGROUPID})
    fake._calls.clear()
    counts = sync_new_registrants('fsrc', skipemail=True)[PROGRAMGROUP]
    assert (counts['added'], counts['unchanged'], counts['excluded'], counts['retry']) == (1, 1, 0, 0)
    assert _usernames(fake, PROGRAMGROUP, 'put') == {'bob'}
    assert _reload_state().last_registration_id == 1003


def test_incremental_syncraces_retries_until_invited(programsetup, bareapp, monkeypatch, tmp_path):
    '''dave has no account. Once syncclub-new has invited him to club-members, the
    program's group is added to that invite'''
    rsu = _retry_setup(programsetup, bareapp, [_registered(1002, 'dave@example.com', timedelta(minutes=3))])
    _patch(monkeypatch, tmp_path, _responses(), rsu=rsu)
    assert sync_new_registrants('fsrc', skipemail=True)[PROGRAMGROUP]['retry'] == 1

    fake = _patch(monkeypatch, tmp_path, _responses(
        invite_rows=[[300, 'dave@example.com', None, None, 0, None]], invitegroup_rows=[[300, GROUPIDS[CLUB]]]), rsu=rsu)
    counts = sync_new_registrants('fsrc', skipemail=True)[PROGRAMGROUP]
    assert (counts['invited'], counts['retry']) == (1, 0)
    assert [b['group_ids'] for b in _writes(fake, 'invites.300', 'put')] == [f'{GROUPIDS[CLUB]},{PROGRAMGROUPID}']
    assert _reload_state().last_registration_id == 1002


def test_incremental_syncraces_gives_up_after_an_hour(programsetup, bareapp, monkeypatch, tmp_path):
    '''someone who registered over an hour ago, or whose registration time can't be read,
    is left to the full sync and doesn't hold back the stored registration id'''
    unreadable = dict(_participant(1003, 'erin@example.com'), registration_date='yesterday')
    rsu = _retry_setup(programsetup, bareapp, [_registered(1002, 'dave@example.com', timedelta(minutes=62)),
                                               unreadable])
    _patch(monkeypatch, tmp_path, _responses(), rsu=rsu)

    counts = sync_new_registrants('fsrc', skipemail=True)[PROGRAMGROUP]

    assert (counts['excluded'], counts['retry']) == (2, 0)
    assert _reload_state().last_registration_id == 1003


def test_incremental_syncraces_warns_once_while_retrying(programsetup, bareapp, monkeypatch, tmp_path, caplog):
    '''the unmatched email warning isn't repeated for someone an earlier run checked'''
    rsu = _retry_setup(programsetup, bareapp, [_registered(1002, 'dave@example.com', timedelta(minutes=3)),
                                               _registered(1003, 'erin@example.com', timedelta(minutes=10))])
    _patch(monkeypatch, tmp_path, _responses(), rsu=rsu)
    with caplog.at_level(logging.WARNING):
        sync_new_registrants('fsrc', skipemail=True)
    assert 'dave@example.com is on no FSRC Community account' in caplog.text
    assert 'erin@example.com' not in caplog.text


# ----------------------------------------------------------------------
# Super > Community Group Dependencies view
# ----------------------------------------------------------------------

def _form(required, dependents):
    return {'requiredgroup': required, 'dependents': {'groupname': dependents}}


@pytest.mark.parametrize('value, expected', [
    ({'groupname': 'train-x, other'}, ['train-x', 'other']),
    ({'groupname': ''}, []),
    ('train-x,other', ['train-x', 'other']),
    (None, []),
])
def test_dependent_names(value, expected):
    assert _dependent_names({'dependents': value}) == expected


def test_validate_accepts_a_good_row(depsetup, bareapp):
    with bareapp.test_request_context('/'):
        g.interest = 'fsrc'
        assert communitygroupdependency_validate('create', _form(CLUB, 'train-x, other')) == []


@pytest.mark.parametrize('form, field, status', [
    (_form('', 'train-x'), 'requiredgroup', 'must be an FSRC Community group name'),
    (_form('club members', 'train-x'), 'requiredgroup', 'must be an FSRC Community group name'),
    (_form(CLUB, ''), 'dependents.groupname', 'select at least one group'),
    (_form(CLUB, 'train-x, bad name'), 'dependents.groupname', 'must be FSRC Community group names'),
    (_form(CLUB, f'train-x, {CLUB}'), 'dependents.groupname', f'must not include {CLUB} itself'),
])
def test_validate_rejects(depsetup, bareapp, form, field, status):
    with bareapp.test_request_context('/'):
        g.interest = 'fsrc'
        assert communitygroupdependency_validate('create', form) == [{'name': field, 'status': status}]


def test_validate_required_group_in_one_row_only(depsetup, bareapp):
    '''a second row for the same required group is refused; editing its own row isn't'''
    dependency = _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    with bareapp.test_request_context('/'):
        g.interest = 'fsrc'
        assert communitygroupdependency_validate('create', _form(CLUB, 'other')) == [
            {'name': 'requiredgroup', 'status': f'{CLUB} already has a row; add these groups to that row'}]
        request.view_args = {'thisid': str(dependency.id)}
        assert communitygroupdependency_validate('edit', _form(CLUB, 'other')) == []


def test_validate_edit_cannot_change_required_group(depsetup, bareapp):
    '''an edit which changes the required group is refused (#766); create sets it freely'''
    dependency = _dependency(depsetup['localinterest'], CLUB, ['board'])
    with bareapp.test_request_context('/'):
        g.interest = 'fsrc'
        request.view_args = {'thisid': str(dependency.id)}
        assert communitygroupdependency_validate('edit', _form('train-x', 'board')) == [
            {'name': 'requiredgroup', 'status': f"can't be changed from {CLUB}; create a new row for train-x"}]
        assert communitygroupdependency_validate('edit', _form(CLUB, 'board, train-x')) == []
        request.view_args = {}
        assert communitygroupdependency_validate('create', _form('train-x', 'board')) == []


def test_picker_get_and_set(depsetup):
    dependency = _dependency(depsetup['localinterest'], CLUB, ['train-x', 'Other'])
    picker = DependentGroupsPicker()

    assert picker.get(dependency) == {'groupname': 'Other, train-x'}
    rows = picker.set({'dependents': {'groupname': 'train-x, social'}})
    assert [r.groupname for r in rows] == ['train-x', 'social']


def test_community_group_names_leaves_out_automatic_groups(depsetup, bareapp, monkeypatch):
    _dependency(depsetup['localinterest'], CLUB, ['renamed-group'])
    groups = [{'id': 1, 'name': 'trust_level_0', 'automatic': True}, {'id': 3, 'name': CLUB, 'automatic': False},
              {'id': 7, 'name': 'train-x', 'automatic': False}]
    fake = FakeDiscourse({'groups.json': lambda params: {'groups': groups if not params.get('page') else []}})
    monkeypatch.setattr(superadmin, 'make_discourse_client', lambda interest: fake)
    with bareapp.test_request_context('/'):
        g.interest = 'fsrc'
        # names in the table are kept, e.g., a group renamed since
        assert community_group_names() == [CLUB, 'renamed-group', 'train-x']
        # once per request
        community_group_names()
    assert len([c for c in fake._calls if c[0] == 'groups.json']) == 2


def test_community_group_names_falls_back_to_table(depsetup, bareapp, monkeypatch, caplog):
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    def unreachable(interest):
        raise ValueError('no config')
    monkeypatch.setattr(superadmin, 'make_discourse_client', unreachable)
    with bareapp.test_request_context('/'), caplog.at_level(logging.WARNING):
        g.interest = 'fsrc'
        assert community_group_names() == [CLUB, 'train-x']
    assert 'could not get FSRC Community groups' in caplog.text


def test_empty_group_members_query_stops_the_sync(depsetup, monkeypatch, tmp_path):
    '''a query which returns nobody for a required group with members, e.g., after it was
    edited, must not remove everyone from the dependent group'''
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    depsetup['maketag'](['alice@example.com'])
    responses = _responses(email_rows=[['alice@example.com', 42]], users={42: ALICE}, members={'train-x': [42]})
    responses['groups.json'] = lambda params: {'groups': [{'id': i, 'name': n, 'user_count': 1}
                                                          for n, i in GROUPIDS.items()]
                                               if not params.get('page') else []}
    fake = _patch(monkeypatch, tmp_path, responses)

    with pytest.raises(ValueError, match='returned nobody for club-members'):
        DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True).import_group()
    assert _nonquery_writes(fake) == []


def test_missing_group_members_query_config(depsetup, bareapp, monkeypatch, tmp_path):
    '''a dependency without the group members query configured fails with a clear message'''
    del bareapp.config['DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC']
    _dependency(depsetup['localinterest'], CLUB, ['train-x'])
    depsetup['maketag'](['alice@example.com'])
    _patch(monkeypatch, tmp_path, _responses(email_rows=[['alice@example.com', 42]],
                                             users={42: {'id': 42, 'username': 'alice'}}))

    with pytest.raises(ValueError, match='DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC must be configured'):
        DbTagCommunitySyncManager('fsrc', 'board', 'train-x', skipemail=True).import_group()
