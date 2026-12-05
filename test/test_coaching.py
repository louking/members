'''
tests for members.coaching (#749)
'''

# standard
import json
from datetime import date

# pypi
import pytest

# homegrown
from members.coaching import (normalize_phone, display_phone, phone_links, question_answer, question_answers,
                              emergency_contacts, participant_contact,
                              fetch_program_contacts, participant_contacts_users, can_view_participant_contacts,
                              program_is_open, open_programs, program_event_ids, PARTICIPANT_CONTACTS_TAG,
                              RSU_TIMEOUT)
from members.model import db, LocalInterest, LocalUser, Tag, Position, UserPosition, TrainingProgram
from loutilities.user.model import Interest, User
from loutilities.user.roles import ROLE_SUPER_ADMIN
from fakecurrentuser import FakeCurrentUser


@pytest.mark.parametrize('raw', [
    '(301) 555-0101',
    '301.555.0101',
    '3015550101',
    '301 555 0101',
    '+1 301-555-0101',
    '1-301-555-0101',
    '+13015550101',
])
def test_normalize_phone_formats(raw):
    assert normalize_phone(raw) == '+13015550101'


@pytest.mark.parametrize('raw', ['555-0107', '', None, '23015550101', '301555010'])
def test_normalize_phone_invalid(raw):
    assert normalize_phone(raw) is None


def test_display_phone():
    assert display_phone('+13015550101') == '(301) 555-0101'


def test_phone_links_valid():
    links = phone_links('301.555.0101')
    assert links['display'] == '(301) 555-0101'
    assert links['tel'] == 'tel:+13015550101'
    # no pre-filled message by default
    assert links['sms'] == 'sms:+13015550101'


def test_phone_links_with_body():
    assert phone_links('301.555.0101', textbody='Are you ok?')['sms'] == 'sms:+13015550101?&body=Are%20you%20ok%3F'


def test_phone_links_invalid_keeps_raw():
    links = phone_links('555-0107')
    assert links == {'raw': '555-0107', 'display': None, 'tel': None, 'sms': None}


# question texts as they appear on race 53524 (FSRC Fall Half Marathon Training Program)
CELL_Q = 'We may need to contact you during a training run. Please supply your cell phone number here.'
EMERGENCY_NAME_Q = 'Emergency Contact Name'
EMERGENCY_PHONE_Q = 'Emergency Contact Phone'


def _questions(cell=None, emergency_name=None, emergency_phone=None):
    questions = [{'question_id': 1, 'question_text': 'How many half marathons have your run?', 'response': '3'}]
    for text, response in ((CELL_Q, cell), (EMERGENCY_NAME_Q, emergency_name), (EMERGENCY_PHONE_Q, emergency_phone)):
        if response is not None:
            questions.append({'question_id': 2, 'question_text': text, 'response': response})
    return questions


def _participant(registration_id, first, last, phone='', **questions):
    return {'registration_id': registration_id,
            'user': {'first_name': first, 'last_name': last, 'phone': phone},
            'question_responses': _questions(**questions)}


def test_question_answer_matches_text_case_insensitively():
    questions = _questions(cell=' 301-555-0101 ', emergency_name='Pat')
    assert question_answer(questions, 'cell phone') == '301-555-0101'
    assert question_answer(questions, 'emergency contact name') == 'Pat'
    assert question_answer(questions, 'emergency contact phone') == ''
    assert question_answer(None, 'cell phone') == ''


def test_participant_contact_prefers_cell_question():
    c = participant_contact(_participant(1, 'Avery', 'Brennan', phone='240-555-0199', cell='301-555-0101',
                                         emergency_name='Jordan Brennan', emergency_phone='301-555-0151'))
    assert c['name'] == 'Avery Brennan'
    assert c['phone']['tel'] == 'tel:+13015550101'
    assert [e['name'] for e in c['emergency']] == ['Jordan Brennan']
    assert c['emergency'][0]['phone']['tel'] == 'tel:+13015550151'


def test_participant_contact_falls_back_to_account_phone():
    c = participant_contact(_participant(1, 'Avery', 'Brennan', phone='240-555-0199', cell=''))
    assert c['phone']['tel'] == 'tel:+12405550199'
    assert c['emergency'] == []


def test_participant_contact_no_phone_at_all():
    c = participant_contact(_participant(1, 'Avery', 'Brennan'))
    assert c['phone'] == {'raw': '', 'display': None, 'tel': None, 'sms': None}


# question texts as they appear on race 50770 (Spires Youth Running Program), which asks for two
# emergency contacts (#761)
SPIRES_QUESTIONS = ('1st Emergency Contact Name', '1st Emergency Contact Phone',
                    '2nd Emergency Contact Name', '2nd Emergency Contact Phone')


def _spires_questions(*responses):
    return [{'question_id': 10 + i, 'question_text': text, 'response': response}
            for i, (text, response) in enumerate(zip(SPIRES_QUESTIONS, responses)) if response is not None]


def test_question_answers_numbers_by_order_without_ordinal():
    questions = [{'question_text': 'Emergency Contact Phone', 'response': ' 301-555-0151 '},
                 {'question_text': 'Emergency Contact Phone (alternate)', 'response': ''}]
    assert question_answers(questions, 'emergency contact phone') == {1: '301-555-0151', 2: ''}
    assert question_answers(None, 'emergency contact phone') == {}


def test_question_answers_numbers_by_leading_ordinal():
    # 2nd asked before 1st still pairs by its ordinal
    questions = [{'question_text': '2nd Emergency Contact Name', 'response': 'Riley'},
                 {'question_text': '1st Emergency Contact Name', 'response': 'Jordan'}]
    assert question_answers(questions, 'emergency contact name') == {2: 'Riley', 1: 'Jordan'}


def test_emergency_contacts_one_contact():
    contacts = emergency_contacts(_questions(emergency_name='Jordan Brennan', emergency_phone='301-555-0151'))
    assert contacts == [{'name': 'Jordan Brennan', 'phone': phone_links('301-555-0151')}]


def test_emergency_contacts_two_contacts():
    contacts = emergency_contacts(_spires_questions('Jordan Brennan', '301-555-0151', 'Riley Brennan', '240-555-0152'))
    assert [c['name'] for c in contacts] == ['Jordan Brennan', 'Riley Brennan']
    assert [c['phone']['tel'] for c in contacts] == ['tel:+13015550151', 'tel:+12405550152']


def test_emergency_contacts_second_without_phone():
    contacts = emergency_contacts(_spires_questions('Jordan Brennan', '301-555-0151', 'Riley Brennan', ''))
    assert [c['name'] for c in contacts] == ['Jordan Brennan']


def test_emergency_contacts_first_phone_question_missing():
    # an unanswered 1st phone doesn't shift the 2nd contact's phone onto the 1st name
    contacts = emergency_contacts(_spires_questions('Jordan Brennan', None, 'Riley Brennan', '240-555-0152'))
    assert contacts == [{'name': 'Riley Brennan', 'phone': phone_links('240-555-0152')}]


def test_emergency_contacts_none_given():
    assert emergency_contacts(_questions(emergency_name='Jordan Brennan', emergency_phone='')) == []
    assert emergency_contacts(None) == []


def test_participant_contact_two_emergency_contacts():
    p = {'registration_id': 1, 'user': {'first_name': 'Avery', 'last_name': 'Brennan', 'phone': '240-555-0199'},
         'question_responses': _spires_questions('Jordan Brennan', '301-555-0151', 'Riley Brennan', '240-555-0152')}
    c = participant_contact(p)
    # Spires has no cell phone question, so the account phone is used
    assert c['phone']['tel'] == 'tel:+12405550199'
    assert [e['name'] for e in c['emergency']] == ['Jordan Brennan', 'Riley Brennan']


class _FakeResponse:
    def __init__(self, data):
        self.status_code = 200
        self.ok = True
        self.text = json.dumps(data)
        self._data = data

    def json(self):
        return self._data


class FakeRsu:
    '''stands in for RunSignupFluent's race and race participants calls

    :param events: {event_id: [participant, ...]}, served results_per_page at a time
    :param starts: {event_id: start_time}, as RunSignUp formats it
    '''
    def __init__(self, events, starts=None):
        self._events = events
        self._starts = starts or {}
        self.calls = []
        self.timeouts = []
        self._path = []
        self._params = None

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        self._path.append(name)
        return self

    def _(self, arg):
        self._path.append(str(arg))
        return self

    def params(self, params):
        self._params = params
        return self

    def get(self, timeout=None):
        path, params = '.'.join(self._path), self._params
        self._path, self._params = [], None
        self.calls.append((path, params))
        self.timeouts.append(timeout)
        if path.endswith('participants'):
            per_page = params['results_per_page']
            start = (params['page'] - 1) * per_page
            event_ids = [int(e) for e in params['event_id'].split(',')]
            # RunSignUp pages across all the requested events together, not each event (#762)
            combined = [(e, p) for e in event_ids for p in self._events[e]][start:start + per_page]
            return _FakeResponse([{'event': {'event_id': e}, 'participants': [p for pe, p in combined if pe == e]}
                                  for e in event_ids])
        return _FakeResponse({'race': {'events': [{'event_id': e, 'start_time': self._starts.get(e, '8/11/2026 18:00')}
                                                  for e in self._events]}})


def test_fetch_program_contacts_all_events_sorted(monkeypatch):
    monkeypatch.setattr('members.coaching.PARTICIPANTS_PER_PAGE', 2)
    rsu = FakeRsu({
        11: [_participant(1, 'Casey', 'Delgado', cell='301-555-0102'),
             _participant(2, 'avery', 'brennan', cell='301-555-0101'),
             _participant(3, 'Zed', 'Adams', cell='301-555-0103')],
        12: [_participant(4, 'Bo', 'Brennan', cell='301-555-0104')],
    })
    contacts = fetch_program_contacts(rsu, 53524, [11, 12])
    assert [c['name'] for c in contacts] == ['Zed Adams', 'avery brennan', 'Bo Brennan', 'Casey Delgado']

    participant_calls = [params for path, params in rsu.calls if path.endswith('participants')]
    # 4 participants at 2 per page: pages 1 and 2 were full, page 3 was empty
    assert [p['page'] for p in participant_calls] == [1, 2, 3]
    assert participant_calls[0]['event_id'] == '11,12'
    assert participant_calls[0]['include_questions'] == 'T'
    assert rsu.timeouts == [RSU_TIMEOUT] * len(rsu.calls)


def test_fetch_program_contacts_pages_across_events(monkeypatch):
    # each event is under a page, but together they fill more than one (#762)
    monkeypatch.setattr('members.coaching.PARTICIPANTS_PER_PAGE', 3)
    rsu = FakeRsu({
        11: [_participant(1, 'Casey', 'Delgado'), _participant(2, 'Avery', 'Brennan')],
        12: [_participant(3, 'Zed', 'Adams'), _participant(4, 'Bo', 'Brennan')],
    })
    contacts = fetch_program_contacts(rsu, 53524, [11, 12])
    assert [c['name'] for c in contacts] == ['Zed Adams', 'Avery Brennan', 'Bo Brennan', 'Casey Delgado']
    assert [params['page'] for path, params in rsu.calls if path.endswith('participants')] == [1, 2]


def test_fetch_program_contacts_no_events():
    rsu = FakeRsu({})
    assert fetch_program_contacts(rsu, 53524, []) == []
    assert rsu.calls == []


def test_program_event_ids_by_start_date():
    # fall and spring seasons share a race, each season its own event (race 53524's layout)
    rsu = FakeRsu({1195327: [], 1105513: [], 951426: []},
                  starts={1195327: '8/11/2026 18:00', 1105513: '2/10/2026 18:00', 951426: '2/10/2025 08:00'})
    fall = TrainingProgram(rsu_race_id=53524, opendate=date(2026, 8, 1), closedate=date(2026, 10, 31))
    spring = TrainingProgram(rsu_race_id=53524, opendate=date(2026, 1, 1), closedate=date(2026, 5, 31))
    assert program_event_ids(rsu, fall) == [1195327]
    assert program_event_ids(rsu, spring) == [1105513]
    assert rsu.timeouts == [RSU_TIMEOUT, RSU_TIMEOUT]
    path, params = rsu.calls[0]
    assert path == 'race.53524'
    assert params == {'most_recent_events_only': 'F'}


def test_program_event_ids_includes_boundary_dates():
    rsu = FakeRsu({1: [], 2: []}, starts={1: '8/1/2026 00:00', 2: '10/31/2026 23:59'})
    program = TrainingProgram(rsu_race_id=53524, opendate=date(2026, 8, 1), closedate=date(2026, 10, 31))
    assert program_event_ids(rsu, program) == [1, 2]


def test_program_event_ids_none_in_dates():
    rsu = FakeRsu({1: []}, starts={1: '2/10/2026 18:00'})
    program = TrainingProgram(rsu_race_id=53524, opendate=date(2027, 1, 1), closedate=date(2027, 5, 31))
    assert program_event_ids(rsu, program) == []


@pytest.fixture
def accesssetup(bare_dbapp, bareapp):
    interest_row = Interest(interest='fsrc', description='FSRC')
    localinterest = LocalInterest(interest_id=None)
    db.session.add_all([interest_row, localinterest])
    db.session.commit()
    localinterest.interest_id = interest_row.id
    db.session.commit()

    def localuser(n):
        user = User(email=f'coach{n}@example.com', name=f'Coach {n}', given_name='Coach', active=True,
                    fs_uniquifier=f'u{n}')
        db.session.add(user)
        db.session.commit()
        lu = LocalUser(name=f'Coach {n}', email=user.email, active=True, interest=localinterest, user_id=user.id)
        db.session.add(lu)
        db.session.commit()
        return user, lu

    tagged = localuser(1)
    byposition = localuser(2)
    expired = localuser(3)
    other = localuser(4)

    tag = Tag(tag=PARTICIPANT_CONTACTS_TAG, description='coaches', interest=localinterest)
    tag.users.append(tagged[1])
    position = Position(position='Training Coach', interest=localinterest)
    tag.positions.append(position)
    db.session.add_all([tag, position])
    db.session.add(UserPosition(interest=localinterest, user=byposition[1], position=position,
                                startdate=date(2026, 1, 1)))
    db.session.add(UserPosition(interest=localinterest, user=expired[1], position=position,
                                startdate=date(2025, 1, 1), finishdate=date(2025, 12, 31)))
    db.session.commit()

    return {'localinterest': localinterest, 'tagged': tagged, 'byposition': byposition, 'expired': expired,
            'other': other}


class _CurrentUser(FakeCurrentUser):
    def __init__(self, user=None, roles=(), authenticated=True):
        super().__init__(roles)
        self.id = user.id if user else None
        self.is_authenticated = authenticated


def test_participant_contacts_users_direct_and_position(accesssetup):
    users = participant_contacts_users(accesssetup['localinterest'], date(2026, 12, 3))
    assert users == {accesssetup['tagged'][1], accesssetup['byposition'][1]}


def test_participant_contacts_users_no_tag(bare_dbapp):
    localinterest = LocalInterest(interest_id=None)
    db.session.add(localinterest)
    db.session.commit()
    assert participant_contacts_users(localinterest) == set()


@pytest.mark.parametrize('who, roles, allowed', [
    ('tagged', (), True),
    ('byposition', (), True),
    ('expired', (), False),
    ('other', (), False),
    ('other', (ROLE_SUPER_ADMIN,), True),
])
def test_can_view_participant_contacts(accesssetup, who, roles, allowed):
    user = _CurrentUser(accesssetup[who][0], roles)
    assert can_view_participant_contacts(user, accesssetup['localinterest']) is allowed


def test_can_view_participant_contacts_not_logged_in(accesssetup):
    assert can_view_participant_contacts(_CurrentUser(authenticated=False), accesssetup['localinterest']) is False


def _program(openbehavior, opendate=date(2026, 8, 1), closedate=date(2026, 11, 30), **kwargs):
    return TrainingProgram(openbehavior=openbehavior, opendate=opendate, closedate=closedate, **kwargs)


@pytest.mark.parametrize('ondate, isopen', [
    (date(2026, 7, 31), False),
    (date(2026, 8, 1), True),
    (date(2026, 11, 30), True),
    (date(2026, 12, 1), False),
])
def test_program_is_open_auto_uses_dates(ondate, isopen):
    assert program_is_open(_program('auto'), ondate) is isopen


@pytest.mark.parametrize('ondate', [date(2026, 7, 31), date(2026, 9, 15), date(2026, 12, 1)])
def test_program_is_open_overrides_dates(ondate):
    assert program_is_open(_program('open'), ondate) is True
    assert program_is_open(_program('closed'), ondate) is False


def test_open_programs_filters_and_sorts(bare_dbapp):
    localinterest = LocalInterest(interest_id=None)
    otherinterest = LocalInterest(interest_id=None)
    db.session.add_all([localinterest, otherinterest])
    db.session.commit()
    db.session.add_all([
        _program('auto', name='Spring 10K', rsu_race_id=1, interest=localinterest,
                 opendate=date(2026, 3, 1), closedate=date(2026, 5, 31)),
        _program('auto', name='Fall Half', rsu_race_id=2, interest=localinterest),
        _program('open', name='Couch to 5K', rsu_race_id=3, interest=localinterest,
                 opendate=date(2027, 1, 1), closedate=date(2027, 3, 31)),
        _program('closed', name='Marathon', rsu_race_id=4, interest=localinterest),
        _program('auto', name='Other Club', rsu_race_id=5, interest=otherinterest),
    ])
    db.session.commit()
    assert [p.name for p in open_programs(localinterest, date(2026, 9, 15))] == ['Couch to 5K', 'Fall Half']


def test_program_event_ids_skips_unreadable_start(bareapp):
    rsu = FakeRsu({1: [], 2: []}, starts={1: '2026-08-11T18:00', 2: '8/11/2026 18:00'})
    program = TrainingProgram(rsu_race_id=53524, opendate=date(2026, 8, 1), closedate=date(2026, 10, 31))
    with bareapp.app_context():
        assert program_event_ids(rsu, program) == [2]
