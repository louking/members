'''
tests for members.coaching (#749)
'''

import pytest

from members.coaching import normalize_phone, display_phone, phone_links, load_demo_participants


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


def test_load_demo_participants_file():
    programs = load_demo_participants()
    assert list(programs) == ['Couch to 5K (demo)', 'Half Marathon Training (demo)']

    for participants in programs.values():
        keys = [(p['last_name'], p['first_name']) for p in participants]
        assert keys == sorted(keys)
        for p in participants:
            # demo numbers must stay in the fictional 555-0100..0199 range
            for links in (p['phone'], p['emergency_phone']):
                if links and links['tel']:
                    exchange, line = links['tel'][-7:-4], int(links['tel'][-4:])
                    assert exchange == '555' and 100 <= line <= 199

    # the demo file deliberately has one malformed phone, one missing phone, and participants
    # with no emergency contact
    allp = [p for ps in programs.values() for p in ps]
    assert [p['phone']['raw'] for p in allp if p['phone']['tel'] is None] == ['555-0107', '']
    assert any(p['emergency_phone'] is None for p in allp)


def test_load_demo_participants_custom_file(tmp_path):
    f = tmp_path / 'p.csv'
    f.write_text(
        'program,first_name,last_name,phone,emergency_contact_name,emergency_contact_phone\n'
        'P, Zed ,Adams,301-555-0101,,\n'
        'P,Amy,adams,301-555-0102,Bob,301-555-0103\n',
        encoding='utf-8')
    programs = load_demo_participants(str(f))
    assert [p['name'] for p in programs['P']] == ['Amy adams', 'Zed Adams']
    assert programs['P'][0]['emergency_phone']['sms'] == 'sms:+13015550103'
    assert programs['P'][1]['emergency_phone'] is None
