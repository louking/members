'''
coaching_admin - admin views for training program coaching
============================================================

Training programs whose participants the coaching participant contacts page shows (#749).
'''

# standard
from datetime import date

# pypi
from flask import current_app
from loutilities.user.tables import DbCrudApiInterestsRolePermissions
from loutilities.user.roles import ROLE_SUPER_ADMIN
from loutilities.timeu import asctime

# homegrown
from . import bp
from ...model import db, LocalInterest, TrainingProgram, trainingprogram_openbehaviors, TRAININGPROGRAM_OPEN_AUTO
from ...coaching import program_is_open, RSU_TIMEOUT
from ...helpers import make_runsignup_fluent_client
from ...community import _rsu_get, RsuResponseError
from ...version import __docversion__

coaching_admin_roles = [ROLE_SUPER_ADMIN]
adminguide = 'https://members.readthedocs.io/en/{docversion}/coaching-admin-guide.html'.format(
    docversion=__docversion__)

isodate = asctime('%Y-%m-%d')

trainingprogram_dbattrs = 'id,interest_id,name,rsu_race_id,openbehavior,opendate,closedate,isopen'.split(',')
trainingprogram_formfields = 'rowid,interest_id,name,rsu_race_id,openbehavior,opendate,closedate,isopen'.split(',')
trainingprogram_dbmapping = dict(zip(trainingprogram_dbattrs, trainingprogram_formfields))
trainingprogram_formmapping = dict(zip(trainingprogram_formfields, trainingprogram_dbattrs))
trainingprogram_dbmapping['opendate'] = lambda formrow: isodate.asc2dt(formrow['opendate']).date()
trainingprogram_formmapping['opendate'] = lambda dbrow: isodate.dt2asc(dbrow.opendate)
trainingprogram_dbmapping['closedate'] = lambda formrow: isodate.asc2dt(formrow['closedate']).date()
trainingprogram_formmapping['closedate'] = lambda dbrow: isodate.dt2asc(dbrow.closedate)
# display only: whether coaches see the program today
trainingprogram_dbmapping['isopen'] = '__readonly__'
trainingprogram_formmapping['isopen'] = lambda dbrow: 'yes' if program_is_open(dbrow) else 'no'


def trainingprogram_validate(action, formdata):
    '''
    check the dates are valid and the close date isn't before the open date, and the
    RunSignUp race id is a number and the race exists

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
