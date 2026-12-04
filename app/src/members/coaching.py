'''
coaching - support for training program coaches
=================================================

Participant contact list for coaches during a training run, see #749.

Participants come from RunSignUp's race participants API for the open training
programs in the trainingprogram table. Nothing about participants is stored.
'''

# standard
from datetime import date, datetime
from re import sub
from urllib.parse import quote

# pypi
from flask import current_app
from loutilities.user.roles import ROLE_SUPER_ADMIN

# homegrown
from .community import _rsu_get
from .helpers import get_tags_users
from .model import Tag, LocalUser, TrainingProgram, TRAININGPROGRAM_OPEN_AUTO, TRAININGPROGRAM_OPEN_OPEN

# users who resolve to this tag (directly or through a current position) can see the
# participant contacts page
PARTICIPANT_CONTACTS_TAG = 'participant contacts'

# registration questions, matched on lowercased question text because question ids
# differ between races
CELL_PHONE_QUESTION = 'cell phone'
EMERGENCY_NAME_QUESTION = 'emergency contact name'
EMERGENCY_PHONE_QUESTION = 'emergency contact phone'

# RunSignUp participants page size
PARTICIPANTS_PER_PAGE = 250

# seconds to wait on each RunSignUp request. Coaches use the page during a run, so a
# stalled request should end with the page's "could not get participants" message
# rather than a long wait and the server's request timeout
RSU_TIMEOUT = 15


def normalize_phone(phone):
    '''
    normalize a US phone number, typed in any format, to +1 followed by 10 digits

    :param phone: phone number as the registrant typed it
    :return: '+1NNNNNNNNNN', or None if it isn't a 10-digit US number
    '''
    digits = sub(r'\D', '', phone or '')
    if len(digits) == 11 and digits[0] == '1':
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return f'+1{digits}'


def display_phone(e164):
    '''
    format a normalized phone number for display

    :param e164: '+1NNNNNNNNNN' from normalize_phone()
    :return: '(NNN) NNN-NNNN'
    '''
    digits = e164[2:]
    return f'({digits[0:3]}) {digits[3:6]}-{digits[6:]}'


def phone_links(phone, textbody=None):
    '''
    build display text and call/text links for a phone number

    no message body by default: coaches write their own (#749). If a body is given it
    uses the ?&body= form, which iOS and Android both accept

    :param phone: phone number as the registrant typed it
    :param textbody: text message body to pre-fill, or None for no body
    :return: dict(raw, display, tel, sms) -- display/tel/sms are None if the number
        can't be normalized, so the page can show the raw value without buttons
    '''
    e164 = normalize_phone(phone)
    if not e164:
        return {'raw': phone or '', 'display': None, 'tel': None, 'sms': None}
    sms = f'sms:{e164}'
    if textbody:
        sms += f'?&body={quote(textbody)}'
    return {'raw': phone, 'display': display_phone(e164), 'tel': f'tel:{e164}', 'sms': sms}


def question_answer(question_responses, phrase):
    '''
    find the answer to the first registration question whose text contains phrase

    :param question_responses: participant's question_responses from RunSignUp
    :param phrase: lowercase text to look for in the question text
    :return: stripped answer, or '' if no such question or no answer
    '''
    for q in question_responses or []:
        if phrase in (q.get('question_text') or '').lower():
            return str(q.get('response') or '').strip()
    return ''


def participant_contact(participant):
    '''
    build the contact record for one RunSignUp participant

    the phone is the answer to the "cell phone during a training run" question, falling
    back to the participant's RunSignUp account phone

    :param participant: participant from RunSignUp's participants API, with include_questions=T
    :return: dict(first_name, last_name, name, phone, emergency_name, emergency_phone) where
        phone is from phone_links() and emergency_phone is from phone_links(), or None if
        there's no emergency contact phone
    '''
    user = participant.get('user') or {}
    questions = participant.get('question_responses')
    first_name = (user.get('first_name') or '').strip()
    last_name = (user.get('last_name') or '').strip()
    phone = question_answer(questions, CELL_PHONE_QUESTION) or (user.get('phone') or '').strip()
    emergency_phone = question_answer(questions, EMERGENCY_PHONE_QUESTION)
    return {
        'first_name': first_name,
        'last_name': last_name,
        'name': f'{first_name} {last_name}',
        'phone': phone_links(phone),
        'emergency_name': question_answer(questions, EMERGENCY_NAME_QUESTION),
        'emergency_phone': phone_links(emergency_phone) if emergency_phone else None,
    }


def program_event_ids(rsu, program):
    '''
    get the RunSignUp events for a training program

    a race may hold several seasons' programs, e.g., spring and fall, each season as its
    own event. A program's events are the race's events which start from its opendate
    through its closedate

    :param rsu: fluent RunSignUp client, from helpers.make_runsignup_fluent_client()
    :param program: TrainingProgram
    :return: [event_id, ...]
    :raises community.RsuResponseError: the RunSignUp request failed
    '''
    # https://runsignup.com/API/race/:race_id/GET
    race = _rsu_get(rsu.race._(program.rsu_race_id).params({'most_recent_events_only': 'F'}),
                    f'race {program.rsu_race_id}', timeout=RSU_TIMEOUT)['race']
    event_ids = []
    for event in race.get('events') or []:
        # start_time is e.g., '8/11/2026 18:00'
        try:
            startdate = datetime.strptime(event.get('start_time') or '', '%m/%d/%Y %H:%M').date()
        except ValueError:
            current_app.logger.warning(f'program_event_ids(): race {program.rsu_race_id} event '
                                       f'{event.get("event_id")} has unexpected start_time '
                                       f'{event.get("start_time")!r}, skipped')
            continue
        if program.opendate <= startdate <= program.closedate:
            event_ids.append(event['event_id'])
    return event_ids


def fetch_program_contacts(rsu, race_id, event_ids):
    '''
    fetch contact records for a training program's participants from RunSignUp

    :param rsu: fluent RunSignUp client, from helpers.make_runsignup_fluent_client()
    :param race_id: RunSignUp race id
    :param event_ids: the program's events, from program_event_ids()
    :return: [participant_contact(), ...] sorted by last name, first name
    :raises community.RsuResponseError: a RunSignUp request failed
    '''
    if not event_ids:
        return []
    event_ids = ','.join(str(e) for e in event_ids)

    registrations = {}
    page = 1
    while True:
        # https://runsignup.com/API/race/:race_id/participants/GET
        # one entry per event, each with its own participants list
        resp = _rsu_get(rsu.race._(race_id).participants.params({
                            'event_id': event_ids,
                            'page': page,
                            'results_per_page': PARTICIPANTS_PER_PAGE,
                            'include_questions': 'T',
                        }), f'race {race_id} participants page {page}', timeout=RSU_TIMEOUT)
        for event in resp:
            for p in event.get('participants') or []:
                registrations[p['registration_id']] = p
        # each event returns up to a page, so a short page from every event means done
        if all(len(event.get('participants') or []) < PARTICIPANTS_PER_PAGE for event in resp):
            break
        page += 1

    contacts = [participant_contact(p) for p in registrations.values()]
    contacts.sort(key=lambda c: (c['last_name'].lower(), c['first_name'].lower()))
    return contacts


def program_is_open(program, ondate=None):
    '''
    check whether coaches can see a training program

    :param program: TrainingProgram
    :param ondate: date to check, default today
    :return: True if openbehavior is 'open', or 'auto' and ondate is from opendate
        through closedate
    '''
    if program.openbehavior == TRAININGPROGRAM_OPEN_OPEN:
        return True
    if program.openbehavior == TRAININGPROGRAM_OPEN_AUTO:
        ondate = ondate or date.today()
        return program.opendate <= ondate <= program.closedate
    return False


def open_programs(localinterest, ondate=None):
    '''
    get the training programs coaches can see

    :param localinterest: LocalInterest
    :param ondate: date to check, default today
    :return: [TrainingProgram, ...] sorted by name
    '''
    programs = TrainingProgram.query.filter_by(interest=localinterest).order_by(TrainingProgram.name).all()
    return [p for p in programs if program_is_open(p, ondate)]


def participant_contacts_users(localinterest, ondate=None):
    '''
    get the users who can see the participant contacts page

    :param localinterest: LocalInterest
    :param ondate: date positions must be active on, default today
    :return: set(LocalUser, ...) -- empty if the tag doesn't exist
    '''
    tags = Tag.query.filter_by(interest=localinterest, tag=PARTICIPANT_CONTACTS_TAG).all()
    users = set()
    get_tags_users(tags, users, ondate or date.today())
    return users


def can_view_participant_contacts(user, localinterest):
    '''
    check whether a user can see the participant contacts page

    :param user: flask_security current_user
    :param localinterest: LocalInterest
    :return: True for a super admin or a user who resolves to PARTICIPANT_CONTACTS_TAG
    '''
    if not user.is_authenticated:
        return False
    if user.has_role(ROLE_SUPER_ADMIN):
        return True
    localuser = LocalUser.query.filter_by(user_id=user.id, interest=localinterest).one_or_none()
    return localuser is not None and localuser in participant_contacts_users(localinterest)
