'''
test_community_trainingprograms - test members.community_races (#740)
=====================================================================
'''

# standard
import logging
from datetime import date, datetime, timedelta, timezone

# pypi
import pytest

# homegrown
from members import community, community_races
from members.community import RsuResponseError
from members.community_races import sync_programs, sync_new_registrants, latest_event, membership_emails, \
    REGISTRATION_CLOSE_MARGIN
from members.model import db, LocalInterest, TrainingProgram, TrainingProgramSyncState, Member, Membership
from loutilities.user.model import Interest
from fakediscourse import FakeDiscourse


RACEID = 53524
FALL_EVENT = 1195327
SPRING_EVENT = 1105513
GROUP = 'train-fall'
GROUPID = 7
INVITE_COLUMNS = ['id', 'email', 'deleted_at', 'invalidated_at', 'redemption_count', 'expires_at']


def _rsutime(dt):
    return dt.strftime('%m/%d/%Y %H:%M')


def _event(event_id, start, regopens, regcloses):
    return {'event_id': event_id, 'start_time': _rsutime(start),
            'registration_periods': [{'registration_opens': _rsutime(regopens),
                                      'registration_closes': _rsutime(regcloses)}]}


def _open_events():
    '''the fall event is the latest and open for registration now; the spring event is
    the previous season's'''
    now = datetime.now().replace(second=0, microsecond=0)
    return [
        _event(FALL_EVENT, datetime(2026, 8, 11, 18, 0), now - timedelta(days=5), now + timedelta(days=5)),
        _event(SPRING_EVENT, datetime(2026, 2, 10, 18, 0), datetime(2026, 1, 13, 0, 1), datetime(2026, 4, 30, 23, 59)),
    ]


def _participant(registration_id, email, event_id=FALL_EVENT, user_id=None, first='Pat', last='Runner',
                 dob='1980-05-01'):
    return {'registration_id': registration_id, 'event_id': event_id,
            'user': {'user_id': user_id or registration_id, 'email': email, 'first_name': first,
                     'last_name': last, 'dob': dob}}


class _Response:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code
        self.ok = status_code < 400
        self.text = '' if data is None else 'json'

    def json(self):
        if self._data is None:
            raise ValueError('not json')
        return self._data


class FakeRaceRsu:
    '''stands in for RunSignupFluent's rsu.race._(id).params({...}).get() and
    rsu.race._(id).participants.params({...}).get()

    :param events: the race's events
    :param participants: every registration, each with its event_id
    :param fail: if True, every call returns HTTP 500
    '''
    def __init__(self, events, participants, fail=False):
        self.race_events = events
        self.registrations = participants
        self.fail = fail
        self.calls = []
        self._path = []
        self._params = None

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        if name == 'race':
            self._path = []
        else:
            self._path.append(name)
        return self

    def _(self, arg):
        return self

    def params(self, params):
        self._params = params
        return self

    def get(self):
        path = '.'.join(self._path)
        self.calls.append((path, self._params))
        if self.fail:
            return _Response(None, 500)
        if path == 'participants':
            events = str(self._params['event_id']).split(',')
            after = self._params.get('after_registration_id')
            matched = [p for p in self.registrations
                       if str(p['event_id']) in events and (after is None or p['registration_id'] > after)]
            per_page = self._params['results_per_page']
            start = (self._params['page'] - 1) * per_page
            page = matched[start:start + per_page]
            return _Response([{'event': {'event_id': int(e)},
                               'participants': [p for p in page if str(p['event_id']) == e]} for e in events])
        return _Response({'race': {'race_id': RACEID, 'events': self.race_events}})

    def participant_calls(self):
        return [params for path, params in self.calls if path == 'participants']

    def race_calls(self):
        return [params for path, params in self.calls if path == '']


@pytest.fixture
def programsetup(bare_dbapp, bareapp):
    interest_row = Interest(interest='fsrc', description='FSRC')
    localinterest = LocalInterest(interest_id=None)
    db.session.add_all([interest_row, localinterest])
    db.session.commit()
    localinterest.interest_id = interest_row.id
    db.session.commit()
    bareapp.config['DISCOURSE_API_INVITES_QUERY_FSRC'] = 10
    bareapp.config['DISCOURSE_API_INVITE_GROUPS_QUERY_FSRC'] = 11
    bareapp.config['DISCOURSE_API_USER_EMAIL_QUERY_FSRC'] = 12

    program = TrainingProgram(interest=localinterest, rsu_race_id=RACEID, name='Fall Half Marathon',
                              openbehavior='auto', opendate=date(2026, 8, 1), closedate=date(2026, 12, 31),
                              communitygroup=GROUP)
    db.session.add(program)
    db.session.commit()
    return {'localinterest': localinterest, 'program': program}


def _member(localinterest, email, user_id, first='Pat', last='Runner', dob=date(1980, 5, 1),
            start=date(2026, 1, 1), end=date(2099, 12, 31)):
    member = Member(interest=localinterest, svc_member_id=str(user_id), given_name=first, family_name=last,
                    dob=dob, email=email)
    membership = Membership(interest=localinterest, member=member, svc_member_id=str(user_id), email=email,
                            start_date=start, end_date=end)
    db.session.add_all([member, membership])
    db.session.commit()
    return membership


def _responses(email_rows=(), invite_rows=(), invitegroup_rows=(), users=None, group_member_ids=()):
    '''FakeDiscourse responses for a full or incremental run

    :param email_rows: [email, user_id] rows for the email lookup query
    :param users: dict of user id -> admin user record, for the user list and lookups
    :param group_member_ids: user ids already in the group
    '''
    users = users or {}
    responses = {
        'admin.users.json': lambda params: list(users.values()) if params['page'] == 1 else [],
        # Discourse returns an empty page past the last one, so an unknown group fails instead of looping
        'groups.json': lambda params: {'groups': [{'id': GROUPID, 'name': GROUP}] if not params.get('page') else []},
        f'groups.{GROUP}.members.json': lambda params: {'members': [{'id': i} for i in group_member_ids],
                                                        'meta': {'total': len(group_member_ids), 'limit': 50}},
        'admin.plugins.explorer.queries.10.run': lambda body: {'columns': INVITE_COLUMNS, 'rows': list(invite_rows),
                                                                'result_count': len(invite_rows)},
        'admin.plugins.explorer.queries.11.run': lambda body: {'columns': ['invite_id', 'group_id'],
                                                                'rows': list(invitegroup_rows),
                                                                'result_count': len(invitegroup_rows)},
        'admin.plugins.explorer.queries.12.run': lambda body: {'columns': ['email', 'user_id'],
                                                                'rows': list(email_rows),
                                                                'result_count': len(email_rows)},
        'invites.json': lambda body: {},
        (f'groups.{GROUPID}.members.json', 'put'): lambda body: {},
        (f'groups.{GROUPID}.members.json', 'delete'): lambda body: {},
    }
    for userid, user in users.items():
        responses[f'admin.users.{userid}.json'] = user
    for row in invite_rows:
        responses[(f'invites.{row[0]}', 'put')] = lambda body: {}
    return responses


def _patch(monkeypatch, tmp_path, rsu, responses):
    fake = FakeDiscourse(responses)
    monkeypatch.setattr(community_races, 'make_runsignup_fluent_client', lambda: rsu)
    monkeypatch.setattr(community, 'make_discourse_client', lambda interest: fake)
    # the base class's import_group() locks community's, sync_new_registrants() its own copy
    monkeypatch.setattr(community, 'COMMUNITY_LOCKFILE', str(tmp_path / 'lock'))
    monkeypatch.setattr(community_races, 'COMMUNITY_LOCKFILE', str(tmp_path / 'lock'))
    return fake


def _writes(fake, path, method):
    return [c[2] for c in fake._calls if c[0] == path and c[1] == method]


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def test_latest_event_and_its_registration_window():
    events = _open_events()
    assert latest_event({'race_id': RACEID, 'events': events}) == (
        FALL_EVENT,
        datetime.strptime(events[0]['registration_periods'][0]['registration_opens'], '%m/%d/%Y %H:%M'),
        datetime.strptime(events[0]['registration_periods'][0]['registration_closes'], '%m/%d/%Y %H:%M'))


def test_latest_event_window_spans_all_periods():
    event = _event(1, datetime(2026, 9, 1, 8, 0), datetime(2026, 7, 15, 0, 1), datetime(2026, 8, 20, 23, 59))
    event['registration_periods'].append({'registration_opens': '8/21/2026 00:00',
                                          'registration_closes': '9/1/2026 12:00'})
    assert latest_event({'events': [event]}) == (1, datetime(2026, 7, 15, 0, 1), datetime(2026, 9, 1, 12, 0))


def test_latest_event_without_periods():
    assert latest_event({'events': [{'event_id': 1, 'start_time': '9/1/2026 08:00'}]}) == (1, None, None)


@pytest.mark.parametrize('events', [
    [],
    # concurrent events: two start last
    [{'event_id': 1, 'start_time': '9/1/2026 08:00'}, {'event_id': 2, 'start_time': '9/1/2026 08:00'}],
])
def test_latest_event_errors(bareapp, events):
    with bareapp.app_context(), pytest.raises(ValueError):
        latest_event({'race_id': RACEID, 'events': events})


def test_membership_emails_by_user_id(programsetup):
    _member(programsetup['localinterest'], 'Club@Example.com ', 555, first='Other', last='Name')
    emails = membership_emails(programsetup['localinterest'], {'user_id': 555, 'first_name': 'Pat',
                                                               'last_name': 'Runner', 'dob': '1980-05-01'},
                               date.today())
    assert emails == {'club@example.com'}


def test_membership_emails_by_name_and_dob(programsetup):
    _member(programsetup['localinterest'], 'club@example.com', 555)
    emails = membership_emails(programsetup['localinterest'], {'user_id': 999, 'first_name': 'Pat',
                                                               'last_name': 'Runner', 'dob': '1980-05-01'},
                               date.today())
    assert emails == {'club@example.com'}


def test_membership_emails_ignores_ended_membership(programsetup):
    _member(programsetup['localinterest'], 'club@example.com', 555, end=date(2025, 12, 31))
    emails = membership_emails(programsetup['localinterest'], {'user_id': 555, 'first_name': 'Pat',
                                                               'last_name': 'Runner', 'dob': '1980-05-01'},
                               date.today())
    assert emails == set()


# ----------------------------------------------------------------------
# full sync
# ----------------------------------------------------------------------

def _program(localinterest, name, group=GROUP, race_id=RACEID, opendate=date(2026, 1, 1),
             closedate=date(2026, 5, 31)):
    program = TrainingProgram(interest=localinterest, rsu_race_id=race_id, name=name, openbehavior='auto',
                              opendate=opendate, closedate=closedate, communitygroup=group)
    db.session.add(program)
    db.session.commit()
    return program


def _state(localinterest, **values):
    state = TrainingProgramSyncState(interest=localinterest, groupname=GROUP, **values)
    db.session.add(state)
    db.session.commit()
    return state


def _reload_state():
    db.session.expire_all()
    return TrainingProgramSyncState.query.filter_by(groupname=GROUP).one_or_none()


def test_full_sync_adds_removes_and_uses_latest_event(programsetup, monkeypatch, tmp_path):
    '''alice (account 42) is added, bob (no account) invited, carol (in the group, not
    registered) removed; only the latest event, fall, is asked for'''
    participants = [_participant(1001, 'alice@example.com'), _participant(1002, 'Bob@Example.com', first='Bob'),
                    _participant(1003, 'spring@example.com', event_id=SPRING_EVENT)]
    rsu = FakeRaceRsu(_open_events(), participants)
    users = {42: {'id': 42, 'username': 'alice'}, 99: {'id': 99, 'username': 'carol'}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['alice@example.com', 42]], users=users,
                                                         group_member_ids=[99]))

    results = sync_programs('fsrc', skipemail=True)

    assert results == {GROUP: {'event_id': FALL_EVENT, 'registrants': 2}}
    assert [p['event_id'] for p in rsu.participant_calls()] == [FALL_EVENT]
    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'put')] == ['alice']
    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'delete')] == ['carol']
    assert [b['email'] for b in _writes(fake, 'invites.json', 'post')] == ['bob@example.com']


def test_full_sync_matches_registration_email_to_club_membership(programsetup, monkeypatch, tmp_path):
    '''a registrant whose email is on no account is synced by their club membership email'''
    _member(programsetup['localinterest'], 'pat.club@example.com', 555)
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'pat.other@example.com', user_id=555)])
    users = {42: {'id': 42, 'username': 'pat'}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['pat.club@example.com', 42]], users=users))

    sync_programs('fsrc', skipemail=True)

    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'put')] == ['pat']
    assert _writes(fake, 'invites.json', 'post') == []


def test_full_sync_after_membership_update_moves_invite_to_matched_account(programsetup, monkeypatch, tmp_path):
    '''someone who registered before the membership table knew them was invited at the
    registration email. Once the membership update adds them, the full sync removes the
    group from that invite and adds their account instead'''
    _member(programsetup['localinterest'], 'pat.club@example.com', 555)
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'pat.other@example.com', user_id=555)])
    users = {42: {'id': 42, 'username': 'pat'}}
    invite_rows = [[300, 'pat.other@example.com', None, None, 0, None]]
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['pat.club@example.com', 42]], users=users,
                                                         invite_rows=invite_rows,
                                                         invitegroup_rows=[[300, GROUPID]]))

    sync_programs('fsrc', skipemail=True)

    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'put')] == ['pat']
    # the invite had only this group, so it's deleted
    assert _writes(fake, 'invites.json', 'delete') == [{'id': 300}]


@pytest.mark.parametrize('members', [
    # no current membership matches
    [],
    # two different people match by name and birth date
    [('one@example.com', 1), ('two@example.com', 2)],
    # the membership email is on no account either
    [('club@example.com', 555)],
])
def test_full_sync_invites_registration_email_without_a_single_match(programsetup, monkeypatch, tmp_path, members):
    for email, user_id in members:
        _member(programsetup['localinterest'], email, user_id)
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'pat.other@example.com', user_id=777)])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    sync_programs('fsrc', skipemail=True)

    assert [b['email'] for b in _writes(fake, 'invites.json', 'post')] == ['pat.other@example.com']


def test_full_sync_empties_group_when_latest_event_has_no_registrants(programsetup, monkeypatch, tmp_path):
    '''the race was renewed: next season's event is the latest and nobody has registered
    yet, so the previous season's registrants are removed'''
    events = _open_events() + [_event(1300000, datetime(2027, 2, 9, 18, 0), datetime(2026, 12, 1, 0, 1),
                                      datetime(2027, 1, 31, 23, 59))]
    rsu = FakeRaceRsu(events, [_participant(1001, 'fall@example.com')])
    users = {41: {'id': 41, 'username': 'fall'}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['fall@example.com', 41]], users=users,
                                                         group_member_ids=[41]))

    assert sync_programs('fsrc') == {GROUP: {'event_id': 1300000, 'registrants': 0}}
    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'delete')] == ['fall']


def test_full_sync_keeps_group_after_event_is_over(programsetup, monkeypatch, tmp_path):
    '''the latest event's date, registration and the program's dates have all passed;
    its registrants stay in the group'''
    events = [_event(FALL_EVENT, datetime(2025, 8, 11, 18, 0), datetime(2025, 6, 1, 0, 1),
                     datetime(2025, 8, 1, 23, 59))]
    rsu = FakeRaceRsu(events, [_participant(1001, 'fall@example.com')])
    users = {41: {'id': 41, 'username': 'fall'}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['fall@example.com', 41]], users=users,
                                                         group_member_ids=[41]))

    assert sync_programs('fsrc') == {GROUP: {'event_id': FALL_EVENT, 'registrants': 1}}
    assert _writes(fake, f'groups.{GROUPID}.members.json', 'delete') == []


def test_full_sync_seasons_in_one_group_sync_once_from_latest_event(programsetup, monkeypatch, tmp_path):
    '''spring and fall programs share the group and race: one sync, from the latest
    event, whatever the programs' dates; spring's registrants are removed'''
    _program(programsetup['localinterest'], 'Spring Half Marathon')
    participants = [_participant(1001, 'fall@example.com'),
                    _participant(1002, 'spring@example.com', event_id=SPRING_EVENT)]
    rsu = FakeRaceRsu(_open_events(), participants)
    users = {41: {'id': 41, 'username': 'fall'}, 42: {'id': 42, 'username': 'spring'}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['fall@example.com', 41],
                                                                     ['spring@example.com', 42]],
                                                         users=users, group_member_ids=[41, 42]))

    assert sync_programs('fsrc', skipemail=True) == {GROUP: {'event_id': FALL_EVENT, 'registrants': 1}}
    assert len(rsu.race_calls()) == 1
    assert [p['event_id'] for p in rsu.participant_calls()] == [FALL_EVENT]
    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'delete')] == ['spring']


def test_full_sync_ignores_program_dates(programsetup, monkeypatch, tmp_path):
    '''the dates only control coach access'''
    programsetup['program'].opendate = date(2020, 1, 1)
    programsetup['program'].closedate = date(2020, 5, 31)
    db.session.commit()
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'fall@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    assert sync_programs('fsrc', skipemail=True) == {GROUP: {'event_id': FALL_EVENT, 'registrants': 1}}


def test_full_sync_group_with_two_races_fails_others_still_run(programsetup, monkeypatch, tmp_path, caplog):
    _program(programsetup['localinterest'], 'Another Program', group='train-other', race_id=88888)
    _program(programsetup['localinterest'], 'Other Race', group='train-other', race_id=99999)
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'fall@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match='failed for train-other'):
        sync_programs('fsrc', skipemail=True)
    assert 'train-other: training programs naming train-other have races [88888, 99999]' in caplog.text
    # train-fall was synced
    assert len(rsu.race_calls()) == 1
    assert [p['event_id'] for p in rsu.participant_calls()] == [FALL_EVENT]


def test_full_sync_race_with_two_groups_fails_others_still_run(programsetup, monkeypatch, tmp_path, caplog):
    '''both groups would get the latest event's registrants'''
    # the fake knows only train-fall, so the conflicting groups are the others
    _program(programsetup['localinterest'], 'Other Program', group='train-other', race_id=88888)
    _program(programsetup['localinterest'], 'Next Season', group='train-next', race_id=88888)
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'fall@example.com')])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match='failed for train-next, train-other'):
        sync_programs('fsrc', skipemail=True)
    assert ("train-next: training programs for race 88888 name groups ['train-next', 'train-other']; "
            "a race can have only one group") in caplog.text
    # train-fall was synced
    assert len(rsu.race_calls()) == 1
    assert fake._calls


def test_full_sync_group_option_checks_other_groups(programsetup, monkeypatch, tmp_path):
    '''the conflicting group needn't be the one asked for'''
    _program(programsetup['localinterest'], 'Next Season', group='train-next')
    rsu = FakeRaceRsu(_open_events(), [])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError, match='failed for train-fall'):
        sync_programs('fsrc', groupname=GROUP)
    assert rsu.calls == []
    assert fake._calls == []


def test_full_sync_group_without_prefix_fails(programsetup, monkeypatch, tmp_path, caplog):
    '''e.g., a row saved before the view checked it'''
    programsetup['program'].communitygroup = 'members'
    db.session.commit()
    rsu = FakeRaceRsu(_open_events(), [])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match='failed for members'):
        sync_programs('fsrc')
    assert "members: training program group members doesn't start with train-" in caplog.text
    assert rsu.calls == []
    assert fake._calls == []


def test_full_sync_mods_group_fails(programsetup, monkeypatch, tmp_path, caplog):
    programsetup['program'].communitygroup = 'train-fall-mods'
    db.session.commit()
    rsu = FakeRaceRsu(_open_events(), [])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match='failed for train-fall-mods'):
        sync_programs('fsrc')
    assert "training program group train-fall-mods ends with -mods; a moderators group can't be synced" in caplog.text
    assert rsu.calls == []
    assert fake._calls == []


def test_full_sync_concurrent_latest_events_fail(programsetup, monkeypatch, tmp_path):
    events = _open_events() + [_event(1300000, datetime(2026, 8, 11, 18, 0), datetime(2026, 6, 1, 0, 1),
                                      datetime(2026, 8, 1, 23, 59))]
    rsu = FakeRaceRsu(events, [])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError):
        sync_programs('fsrc')
    assert rsu.participant_calls() == []
    assert fake._calls == []


def test_full_sync_skips_programs_without_group(programsetup, monkeypatch, tmp_path):
    programsetup['program'].communitygroup = None
    db.session.commit()
    rsu = FakeRaceRsu(_open_events(), [])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    assert sync_programs('fsrc') == {}
    assert rsu.calls == []


def test_full_sync_failure_continues_and_raises(programsetup, monkeypatch, tmp_path):
    _program(programsetup['localinterest'], 'Another Program', group='train-other', race_id=88888)
    rsu = FakeRaceRsu(_open_events(), [], fail=True)
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError, match='train-fall, train-other'):
        sync_programs('fsrc')
    # both groups were tried
    assert len(rsu.race_calls()) == 2


def test_full_sync_group_option(programsetup, monkeypatch, tmp_path):
    _program(programsetup['localinterest'], 'Another Program', group='train-other', race_id=88888)
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'fall@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    assert list(sync_programs('fsrc', skipemail=True, groupname=GROUP)) == [GROUP]
    assert len(rsu.race_calls()) == 1


def test_full_sync_refreshes_stored_latest_event(programsetup, monkeypatch, tmp_path):
    _state(programsetup['localinterest'], rsu_race_id=RACEID, rsu_event_id=SPRING_EVENT,
           last_registration_id=1000, last_checked_at=datetime(2026, 11, 1))
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'fall@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    sync_programs('fsrc', skipemail=True)

    state = _reload_state()
    assert state.rsu_event_id == FALL_EVENT and state.regrefreshed_at is not None
    # the incremental sync's own state is left alone
    assert state.last_registration_id == 1000 and state.last_checked_at == datetime(2026, 11, 1)


def test_full_sync_dryrun_stores_nothing(programsetup, monkeypatch, tmp_path):
    _state(programsetup['localinterest'], rsu_race_id=RACEID, rsu_event_id=SPRING_EVENT,
           last_registration_id=1000, last_checked_at=datetime(2026, 11, 1))
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'bob@example.com')])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    sync_programs('fsrc', dryrun=True)

    assert _writes(fake, 'invites.json', 'post') == []
    assert _reload_state().rsu_event_id == SPRING_EVENT


# ----------------------------------------------------------------------
# incremental sync
# ----------------------------------------------------------------------

def _fresh_state(localinterest, regopens, regcloses, **values):
    '''state refreshed just now for the fall event'''
    values.setdefault('last_registration_id', 1001)
    values.setdefault('last_checked_at', datetime(2026, 11, 1))
    return _state(localinterest, rsu_race_id=RACEID, rsu_event_id=FALL_EVENT, regopens=regopens, regcloses=regcloses,
                  regrefreshed_at=datetime.now(timezone.utc).replace(tzinfo=None), **values)


def test_first_run_records_highest_registration_id_and_adds_nobody(programsetup, monkeypatch, tmp_path):
    '''registration is closed, but a first run polls anyway, so registrations after it
    are caught whenever registration opens'''
    events = [_event(FALL_EVENT, datetime(2026, 8, 11, 18, 0), datetime(2026, 6, 1, 0, 1),
                     datetime(2026, 8, 1, 23, 59))]
    rsu = FakeRaceRsu(events, [_participant(1001, 'a@example.com'), _participant(1005, 'b@example.com')])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    results = sync_new_registrants('fsrc')

    assert results[GROUP]['initialized'] == 1005
    assert 'after_registration_id' not in rsu.participant_calls()[0]
    assert fake._calls == []
    state = _reload_state()
    assert state.last_registration_id == 1005
    assert state.last_checked_at is not None
    assert state.rsu_race_id == RACEID and state.rsu_event_id == FALL_EVENT
    assert state.regcloses == datetime(2026, 8, 1, 23, 59)


def test_new_registrants_added_or_invited(programsetup, monkeypatch, tmp_path):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5))
    participants = [_participant(1001, 'old@example.com'), _participant(1002, 'alice@example.com'),
                    _participant(1003, 'bob@example.com', first='Bob')]
    rsu = FakeRaceRsu(_open_events(), participants)
    users = {42: {'id': 42, 'username': 'alice', 'groups': []}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['alice@example.com', 42]], users=users))

    counts = sync_new_registrants('fsrc', skipemail=True)[GROUP]

    assert counts['new'] == 2 and counts['added'] == 1 and counts['invited'] == 1
    assert rsu.participant_calls()[0]['after_registration_id'] == 1001
    assert rsu.participant_calls()[0]['event_id'] == FALL_EVENT
    # stored event used, no race call
    assert rsu.race_calls() == []
    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'put')] == ['alice']
    assert [b['email'] for b in _writes(fake, 'invites.json', 'post')] == ['bob@example.com']
    # add only; the full user list is never fetched
    assert _writes(fake, f'groups.{GROUPID}.members.json', 'delete') == []
    assert not [c for c in fake._calls if c[0] == 'admin.users.json']
    assert _reload_state().last_registration_id == 1003


def test_new_registrant_matched_to_club_membership(programsetup, monkeypatch, tmp_path):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5))
    _member(programsetup['localinterest'], 'pat.club@example.com', 555)
    rsu = FakeRaceRsu(_open_events(), [_participant(1002, 'pat.other@example.com', user_id=999)])
    users = {42: {'id': 42, 'username': 'pat', 'groups': []}}
    fake = _patch(monkeypatch, tmp_path, rsu, _responses(email_rows=[['pat.club@example.com', 42]], users=users))

    counts = sync_new_registrants('fsrc', skipemail=True)[GROUP]

    assert counts['added'] == 1 and counts['invited'] == 0
    assert [b['usernames'] for b in _writes(fake, f'groups.{GROUPID}.members.json', 'put')] == ['pat']


def test_unmatched_new_registrant_invited_and_logged(programsetup, monkeypatch, tmp_path, caplog):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5))
    rsu = FakeRaceRsu(_open_events(), [_participant(1002, 'pat.other@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with caplog.at_level(logging.WARNING):
        counts = sync_new_registrants('fsrc', skipemail=True)[GROUP]

    assert counts['invited'] == 1
    assert 'registration 1002 email pat.other@example.com is on no FSRC Community account' in caplog.text


def test_registration_closed_not_polled(programsetup, monkeypatch, tmp_path):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=30),
                 now - REGISTRATION_CLOSE_MARGIN - timedelta(minutes=5))
    rsu = FakeRaceRsu(_open_events(), [_participant(1002, 'a@example.com')])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    counts = sync_new_registrants('fsrc')[GROUP]

    assert counts['closed'] is True
    assert rsu.calls == []
    assert fake._calls == []
    assert _reload_state().last_checked_at > datetime(2026, 11, 1)


def test_polled_within_margin_after_close(programsetup, monkeypatch, tmp_path):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=30),
                 now - REGISTRATION_CLOSE_MARGIN + timedelta(minutes=5))
    rsu = FakeRaceRsu(_open_events(), [])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    counts = sync_new_registrants('fsrc')[GROUP]

    assert counts['closed'] is False
    assert len(rsu.participant_calls()) == 1
    assert rsu.race_calls() == []


def test_latest_event_refreshed_once_a_day(programsetup, monkeypatch, tmp_path):
    '''the race was renewed since the last refresh: the new event is polled, and the
    stored registration id from the old event still works'''
    stale = datetime.now(timezone.utc).replace(tzinfo=None) - community_races.REGISTRATION_REFRESH_EVERY
    _state(programsetup['localinterest'], rsu_race_id=RACEID, rsu_event_id=SPRING_EVENT,
           regopens=datetime(2026, 1, 13), regcloses=datetime(2026, 4, 30), regrefreshed_at=stale,
           last_registration_id=1001, last_checked_at=datetime(2026, 11, 1))
    rsu = FakeRaceRsu(_open_events(), [_participant(1002, 'new@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    counts = sync_new_registrants('fsrc', skipemail=True)[GROUP]

    assert counts['closed'] is False and counts['invited'] == 1
    assert len(rsu.race_calls()) == 1
    assert rsu.participant_calls()[0]['event_id'] == FALL_EVENT
    state = _reload_state()
    assert state.rsu_event_id == FALL_EVENT
    assert state.regrefreshed_at > stale
    assert state.last_registration_id == 1002


def test_changed_race_refreshes_latest_event(programsetup, monkeypatch, tmp_path):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=30), now - timedelta(days=20))
    programsetup['program'].rsu_race_id = 60000
    db.session.commit()
    rsu = FakeRaceRsu(_open_events(), [])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    counts = sync_new_registrants('fsrc')[GROUP]

    assert counts['closed'] is False
    assert len(rsu.race_calls()) == 1
    assert _reload_state().rsu_race_id == 60000


def test_dryrun_after_registration_id_polls_when_closed_and_stores_nothing(programsetup, monkeypatch, tmp_path,
                                                                           capsys):
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=60), now - timedelta(days=30),
                 last_registration_id=1005)
    rsu = FakeRaceRsu(_open_events(), [_participant(1002, 'bob@example.com')])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    counts = sync_new_registrants('fsrc', dryrun=True, groupname=GROUP, after_registration_id=1000)[GROUP]

    assert counts['invited'] == 1
    assert rsu.participant_calls()[0]['after_registration_id'] == 1000
    assert _writes(fake, 'invites.json', 'post') == []
    assert f'[DRY RUN] {GROUP}: create invite for bob@example.com' in capsys.readouterr().out
    state = _reload_state()
    assert state.last_registration_id == 1005
    assert state.last_checked_at == datetime(2026, 11, 1)


def test_dryrun_first_run_stores_nothing(programsetup, monkeypatch, tmp_path):
    rsu = FakeRaceRsu(_open_events(), [_participant(1001, 'a@example.com')])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    assert sync_new_registrants('fsrc', dryrun=True)[GROUP]['initialized'] == 1001
    assert _reload_state() is None


def test_after_registration_id_needs_group(programsetup):
    with pytest.raises(ValueError):
        sync_new_registrants('fsrc', after_registration_id=1000)


def test_incremental_group_with_two_races_fails(programsetup, monkeypatch, tmp_path):
    _program(programsetup['localinterest'], 'Other Race', race_id=99999)
    rsu = FakeRaceRsu(_open_events(), [])
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError, match=GROUP):
        sync_new_registrants('fsrc')
    assert rsu.calls == []


def test_incremental_race_with_two_groups_fails(programsetup, monkeypatch, tmp_path):
    _program(programsetup['localinterest'], 'Next Season', group='train-next')
    rsu = FakeRaceRsu(_open_events(), [])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError, match='failed for train-fall, train-next'):
        sync_new_registrants('fsrc')
    assert rsu.calls == []
    assert fake._calls == []
    assert TrainingProgramSyncState.query.count() == 0


def test_incremental_group_without_prefix_fails(programsetup, monkeypatch, tmp_path):
    programsetup['program'].communitygroup = 'members'
    db.session.commit()
    rsu = FakeRaceRsu(_open_events(), [])
    fake = _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError, match='failed for members'):
        sync_new_registrants('fsrc')
    assert rsu.calls == []
    assert fake._calls == []
    assert TrainingProgramSyncState.query.count() == 0


def test_short_rsu_failure_logged_not_raised(programsetup, monkeypatch, tmp_path, caplog):
    lastok = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5),
                 last_checked_at=lastok)
    rsu = FakeRaceRsu(_open_events(), [], fail=True)
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with caplog.at_level(logging.ERROR):
        counts = sync_new_registrants('fsrc')[GROUP]

    assert counts['failed'] is True
    assert 'HTTP 500' in caplog.text
    state = _reload_state()
    assert state.last_checked_at == lastok and state.failure_reported_at is None


def test_rsu_failure_past_threshold_reported_once(programsetup, monkeypatch, tmp_path):
    lastok = datetime.now(timezone.utc).replace(tzinfo=None) - community.RSU_FAILURE_REPORT_AFTER - timedelta(minutes=1)
    now = datetime.now()
    _fresh_state(programsetup['localinterest'], now - timedelta(days=5), now + timedelta(days=5),
                 last_checked_at=lastok)
    rsu = FakeRaceRsu(_open_events(), [], fail=True)
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError, match=GROUP):
        sync_new_registrants('fsrc')
    assert _reload_state().failure_reported_at is not None

    # the next failing run only logs
    counts = sync_new_registrants('fsrc')[GROUP]
    assert counts['failed'] is True

    # and a successful one clears the report
    rsu.fail = False
    sync_new_registrants('fsrc')
    assert _reload_state().failure_reported_at is None


def test_first_run_rsu_failure_raises(programsetup, monkeypatch, tmp_path):
    rsu = FakeRaceRsu(_open_events(), [], fail=True)
    _patch(monkeypatch, tmp_path, rsu, _responses())

    with pytest.raises(RuntimeError):
        sync_new_registrants('fsrc')


# ----------------------------------------------------------------------
# Training Programs view validation
# ----------------------------------------------------------------------

@pytest.mark.parametrize('group, ok', [
    ('', True),
    ('train-halfmara', True),
    ('train-Half_2026.fall', True),
    ('train-' + 'x' * 58, True),
    # the full sync empties a group of everyone else, so only training groups
    ('members', False),
    ('Train-halfmara', False),
    ('train-', False),
    ('train-half/mara', False),
    ('train-half mara', False),
    ('train-?x=1', False),
    ('train-' + 'x' * 59, False),
    # the training group's moderators
    ('train-halfmara-mods', False),
    ('train-demo', True),
])
def test_trainingprogram_validate_community_group(bareapp, group, ok):
    from members.views.admin.coaching_admin import trainingprogram_validate
    formdata = {'opendate': '2026-08-01', 'closedate': '2026-12-31', 'communitygroup': group,
                # not a number, so validation stops before asking RunSignUp
                'rsu_race_id': 'x'}
    with bareapp.app_context():
        results = trainingprogram_validate('edit', formdata)
    assert ('communitygroup' not in [r['name'] for r in results]) == ok
