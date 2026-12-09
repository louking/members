'''
coaching_admin - admin views for training program coaching
============================================================

Training programs whose participants the coaching participant contacts page shows (#749).
'''

# standard
from datetime import date
from re import fullmatch, escape

# pypi
from flask import current_app
from loutilities.user.tables import DbCrudApiInterestsRolePermissions
from loutilities.user.roles import ROLE_SUPER_ADMIN
from loutilities.timeu import asctime

# homegrown
from . import bp
from ...model import db, LocalInterest, TrainingProgram, trainingprogram_openbehaviors, TRAININGPROGRAM_OPEN_AUTO, \
    TRAININGPROGRAM_GROUP_LEN, TRAININGPROGRAM_GROUP_PREFIX, TRAININGPROGRAM_GROUP_MODS_SUFFIX
from ...coaching import program_is_open, RSU_TIMEOUT
from ...helpers import make_runsignup_fluent_client
from ...community import _rsu_get, RsuResponseError
from ...version import __docversion__

coaching_admin_roles = [ROLE_SUPER_ADMIN]
adminguide = 'https://members.readthedocs.io/en/{docversion}/coaching-admin-guide.html'.format(
    docversion=__docversion__)

isodate = asctime('%Y-%m-%d')

trainingprogram_dbattrs = 'id,interest_id,name,rsu_race_id,openbehavior,opendate,closedate,isopen,communitygroup'.split(',')
trainingprogram_formfields = 'rowid,interest_id,name,rsu_race_id,openbehavior,opendate,closedate,isopen,communitygroup'.split(',')
trainingprogram_dbmapping = dict(zip(trainingprogram_dbattrs, trainingprogram_formfields))
trainingprogram_formmapping = dict(zip(trainingprogram_formfields, trainingprogram_dbattrs))
trainingprogram_dbmapping['opendate'] = lambda formrow: isodate.asc2dt(formrow['opendate']).date()
trainingprogram_formmapping['opendate'] = lambda dbrow: isodate.dt2asc(dbrow.opendate)
trainingprogram_dbmapping['closedate'] = lambda formrow: isodate.asc2dt(formrow['closedate']).date()
trainingprogram_formmapping['closedate'] = lambda dbrow: isodate.dt2asc(dbrow.closedate)
# display only: whether coaches see the program today
trainingprogram_dbmapping['isopen'] = '__readonly__'
trainingprogram_formmapping['isopen'] = lambda dbrow: 'yes' if program_is_open(dbrow) else 'no'
trainingprogram_dbmapping['communitygroup'] = lambda formrow: (formrow['communitygroup'] or '').strip() or None


def trainingprogram_validate(action, formdata):
    '''
    check the dates are valid and the close date isn't before the open date, the
    FSRC Community group is a valid group name, and the RunSignUp race id is a number
    and the race exists

    :param action: editor action, e.g. 'create', 'edit'
    :param formdata: editor form data
    :return: [{'name': field, 'status': message}, ...]
    '''
    results = []
    if action not in ('create', 'edit'):
        return results

    dates = {}
    for field in ('opendate', 'closedate'):
        try:
            dates[field] = date.fromisoformat(formdata.get(field) or '')
        except ValueError:
            results.append({'name': field, 'status': 'must be a date, yyyy-mm-dd'})
    if len(dates) == 2 and dates['closedate'] < dates['opendate']:
        results.append({'name': 'closedate', 'status': 'must be on or after Open Date'})

    # the name goes into FSRC Community API paths, so only the characters a Discourse
    # group name can have. The full sync removes anyone who isn't a registrant, so the
    # prefix keeps it from naming a club, committee or position group, and the suffix
    # check from naming the training group's moderators group
    group = (formdata.get('communitygroup') or '').strip()
    maxrest = TRAININGPROGRAM_GROUP_LEN - len(TRAININGPROGRAM_GROUP_PREFIX)
    if group and not fullmatch(escape(TRAININGPROGRAM_GROUP_PREFIX) + r'[A-Za-z0-9_.-]{1,%d}' % maxrest, group):
        results.append({'name': 'communitygroup',
                        'status': f'must be an FSRC Community group name starting with {TRAININGPROGRAM_GROUP_PREFIX}, '
                                  f'then letters, digits, _ . or -'})
    elif group.endswith(TRAININGPROGRAM_GROUP_MODS_SUFFIX):
        results.append({'name': 'communitygroup',
                        'status': f'must not be a moderators group (ending with {TRAININGPROGRAM_GROUP_MODS_SUFFIX}); '
                                  f'name the training group itself'})

    race_id = str(formdata.get('rsu_race_id') or '').strip()
    if not race_id.isdigit():
        results.append({'name': 'rsu_race_id', 'status': 'must be a RunSignUp race id (a number)'})
        return results

    try:
        # https://runsignup.com/API/race/:race_id/GET
        _rsu_get(make_runsignup_fluent_client().race._(int(race_id)).params({'most_recent_events_only': 'T'}),
                 f'race {race_id}', timeout=RSU_TIMEOUT)
    except RsuResponseError as e:
        current_app.logger.info(f'trainingprogram_validate(): {e}')
        results.append({'name': 'rsu_race_id', 'status': 'RunSignUp has no race with this id, or could not be reached'})

    return results


trainingprograms_view = DbCrudApiInterestsRolePermissions(
    roles_accepted=coaching_admin_roles,
    app=bp,
    db=db,
    local_interest_model=LocalInterest,
    model=TrainingProgram,
    version_id_col='version_id',  # optimistic concurrency control
    template='datatables.jinja2',
    templateargs={'adminguide': adminguide},
    pagename='Training Programs',
    endpoint='admin.trainingprograms',
    endpointvalues={'interest': '<interest>'},
    rule='/<interest>/trainingprograms',
    dbmapping=trainingprogram_dbmapping,
    formmapping=trainingprogram_formmapping,
    checkrequired=True,
    validate=trainingprogram_validate,
    clientcolumns=[
        {'data': 'name', 'name': 'name', 'label': 'Name',
         'className': 'field_req',
         'fieldInfo': 'name coaches see on the Participant Contacts page',
         },
        {'data': 'rsu_race_id', 'name': 'rsu_race_id', 'label': 'RSU Race ID',
         'className': 'field_req',
         'fieldInfo': 'programs can share a race, e.g., spring and fall seasons. A program uses the race\'s '
                      'events which start from Open Date through Close Date',
         },
        {'data': 'openbehavior', 'name': 'openbehavior', 'label': 'Open Behavior',
         'className': 'field_req',
         'type': 'select2',
         'options': trainingprogram_openbehaviors,
         'ed': {'def': TRAININGPROGRAM_OPEN_AUTO},
         'fieldInfo': '<i>auto</i> shows the program to coaches from Open Date through Close Date. '
                      '<i>open</i> or <i>closed</i> overrides the dates, e.g., for testing',
         },
        {'data': 'opendate', 'name': 'opendate', 'label': 'Open Date',
         'type': 'datetime',
         'className': 'field_req',
         'fieldInfo': 'first day coaches see the program. The program\'s RunSignUp event must start on or after this date',
         },
        {'data': 'closedate', 'name': 'closedate', 'label': 'Close Date',
         'type': 'datetime',
         'className': 'field_req',
         'fieldInfo': 'last day coaches see the program. The program\'s RunSignUp event must start on or before this date',
         },
        {'data': 'isopen', 'name': 'isopen', 'label': 'Open Now',
         'type': 'readonly',
         'fieldInfo': 'whether coaches see the program today',
         },
        {'data': 'communitygroup', 'name': 'communitygroup', 'label': 'FSRC Community Group',
         'fieldInfo': 'FSRC Community group name, starting with train-, to sync the registrants of the race\'s latest '
                      'event to, within '
                      'minutes of registering. Programs with the same group must have the same race, and programs with the same race '
                      'must not name different groups. Leave blank to not sync',
         },
    ],
    servercolumns=None,  # not server side
    idSrc='rowid',
    buttons=['create', 'editRefresh', 'remove'],
    dtoptions={
        'scrollCollapse': True,
        'scrollX': True,
        'scrollXInner': "100%",
        'scrollY': True,
    },
)
trainingprograms_view.register()
