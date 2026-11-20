'''
coaching - support for training program coaches
=================================================

Participant contact list for coaches during a training run, see #749.

For now the participants come from a canned demo file, so coaches can try the page
on their phones before choosing between this and a Google sheet. Real participants
will come from RunSignUp's race participants API, for the races in the training
program table defined in #740.
'''

# standard
from csv import DictReader
from os.path import dirname, join
from re import sub
from urllib.parse import quote

DEMO_PARTICIPANTS_FILE = join(dirname(__file__), 'coaching_demo_participants.csv')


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


def load_demo_participants(filename=DEMO_PARTICIPANTS_FILE):
    '''
    load the canned demo participants, grouped by program

    :param filename: csv file with columns program, first_name, last_name, phone,
        emergency_contact_name, emergency_contact_phone
    :return: {program: [participant, ...]} with programs in file order and
        participants sorted by last name, first name. Each participant is a dict with
        name, phone (from phone_links()), emergency_name, emergency_phone (from
        phone_links(), or None if there's no emergency contact)
    '''
    programs = {}
    with open(filename, newline='', encoding='utf-8') as f:
        for row in DictReader(f):
            emergency_phone = row['emergency_contact_phone'].strip()
            participant = {
                'first_name': row['first_name'].strip(),
                'last_name': row['last_name'].strip(),
                'name': f'{row["first_name"].strip()} {row["last_name"].strip()}',
                'phone': phone_links(row['phone'].strip()),
                'emergency_name': row['emergency_contact_name'].strip(),
                'emergency_phone': phone_links(emergency_phone) if emergency_phone else None,
            }
            programs.setdefault(row['program'].strip(), []).append(participant)

    for participants in programs.values():
        participants.sort(key=lambda p: (p['last_name'].lower(), p['first_name'].lower()))
    return programs
