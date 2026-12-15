'''
leadership_tasks_superadmin - administrative task handling for superuser
==============================================================================
'''
# standard
from re import match, fullmatch

# pypi
from flask import current_app, g, request

# homegrown
from . import bp
from ...model import db
from ...model import LocalInterest, EmailTemplate, DocTemplate, CommunityGroupDependency, CommunityGroupDependent, \
    CommunityGroupRemoval, COMMUNITYGROUP_LEN
from ...community import make_discourse_client
from ...helpers import localinterest
from ...version import __docversion__

from loutilities.user.roles import ROLE_SUPER_ADMIN
from loutilities.user.tables import DbCrudApiInterestsRolePermissions, DteDbOptionsPickerBase
from loutilities.tables import REGEX_EMAIL, SEPARATOR

class ParameterError(Exception): pass

debug = False

adminguide = 'https://members.readthedocs.io/en/{docversion}/super-admin-guide.html'.format(docversion=__docversion__)

##########################################################################################
# emailtemplates endpoint
###########################################################################################

emailtemplate_dbattrs = 'id,interest_id,templatename,subject,template,from_email'.split(',')
emailtemplate_formfields = 'rowid,interest_id,templatename,subject,template,from_email'.split(',')
emailtemplate_dbmapping = dict(zip(emailtemplate_dbattrs, emailtemplate_formfields))
emailtemplate_formmapping = dict(zip(emailtemplate_formfields, emailtemplate_dbattrs))

def emailtemplate_validate(action, formdata):
    results = []

    field = 'from_email'
    if formdata[field]:
        if not match(REGEX_EMAIL, formdata[field]):
            results.append({'name': field, 'status': 'please specify correct email format'})

    return results

emailtemplate_view = DbCrudApiInterestsRolePermissions(
    roles_accepted=[ROLE_SUPER_ADMIN],
    local_interest_model=LocalInterest,
    app=bp,  # use blueprint instead of app
    db=db,
    model=EmailTemplate,
    version_id_col='version_id',  # optimistic concurrency control
    template='datatables.jinja2',
    templateargs={'adminguide': adminguide},
    pagename='Email Templates',
    endpoint='admin.emailtemplates',
    endpointvalues={'interest': '<interest>'},
    rule='/<interest>/emailtemplates',
    dbmapping=emailtemplate_dbmapping,
    formmapping=emailtemplate_formmapping,
    checkrequired=True,
    validate=emailtemplate_validate,
    clientcolumns=[
        {'data': 'templatename', 'name': 'templatename', 'label': 'Template Name',
         'className': 'field_req',
         '_unique': True,
         },
        {'data': 'subject', 'name': 'subject', 'label': 'Subject',
         'className': 'field_req',
         },
        {'data': 'from_email', 'name': 'from_email', 'label': 'From Email',
         'fieldInfo': 'optional from address for this template, if empty uses From Email from Interest Attributes'
         },
        {'data': 'template', 'name': 'template', 'label': 'Template',
         'type': 'textarea',
         'render': '$.fn.dataTable.render.ellipsis( 40 )',
         'className': 'field_req',
         'fieldInfo': 'html with template substitution for text like {{member}}, {{membertasks}}, {{expires}}',
         },
    ],
    servercolumns=None,  # not server side
    idSrc='rowid',
    buttons=['create', 'editRefresh', 'csv'],
    dtoptions={
        'scrollCollapse': True,
        'scrollX': True,
        'scrollXInner': "100%",
        'scrollY': True,
    },
)
emailtemplate_view.register()

##########################################################################################
# doctemplates endpoint
###########################################################################################

doctemplate_dbattrs = 'id,interest_id,templatename,template'.split(',')
doctemplate_formfields = 'rowid,interest_id,templatename,template'.split(',')
doctemplate_dbmapping = dict(zip(doctemplate_dbattrs, doctemplate_formfields))
doctemplate_formmapping = dict(zip(doctemplate_formfields, doctemplate_dbattrs))

doctemplate_view = DbCrudApiInterestsRolePermissions(
    roles_accepted=[ROLE_SUPER_ADMIN],
    local_interest_model=LocalInterest,
    app=bp,  # use blueprint instead of app
    db=db,
    model=DocTemplate,
    version_id_col='version_id',  # optimistic concurrency control
    template='datatables.jinja2',
    templateargs={'adminguide': adminguide},
    pagename='Document Templates',
    endpoint='admin.doctemplates',
    endpointvalues={'interest': '<interest>'},
    rule='/<interest>/doctemplates',
    dbmapping=doctemplate_dbmapping,
    formmapping=doctemplate_formmapping,
    checkrequired=True,
    clientcolumns=[
        {'data': 'templatename', 'name': 'templatename', 'label': 'Template Name',
         'className': 'field_req',
         '_unique': True,
         },
        {'data': 'template', 'name': 'template', 'label': 'Template',
         'type': 'textarea',
         'render': '$.fn.dataTable.render.ellipsis( 40 )',
         'className': 'field_req',
         'fieldInfo': 'html with template substitution for text like {{member}}, {{membertasks}}, {{expires}}',
         },
    ],
    servercolumns=None,  # not server side
    idSrc='rowid',
    buttons=['create', 'editRefresh', 'csv'],
    dtoptions={
        'scrollCollapse': True,
        'scrollX': True,
        'scrollXInner': "100%",
        'scrollY': True,
    },
)
doctemplate_view.register()


##########################################################################################
# communitygroupdependencies endpoint (#750)
###########################################################################################

# the characters a Discourse group name can have. The names are used to look up the
# groups whose members the sync removes, so a typo is refused rather than ignored
COMMUNITYGROUP_NAME_REGEX = r'[A-Za-z0-9_.-]{1,%d}' % COMMUNITYGROUP_LEN

def community_group_names():
    '''
    names of the FSRC Community groups, for the Community Group Dependencies options

    Fetched from the FSRC Community once per request. Automatic groups (trust levels,
    staff) are left out, since their members can't be changed. Names already in the
    table are included, so a row still shows a group which has since been renamed or
    deleted. If the FSRC Community can't be reached, only those are offered.

    :return: sorted list of group names
    '''
    if 'communitygroupnames' not in g:
        thisinterest = localinterest()
        names = set()
        for dependency in CommunityGroupDependency.query.filter_by(interest=thisinterest).all():
            names.add(dependency.requiredgroup)
            names |= {dep.groupname for dep in dependency.dependents}
        try:
            discourse = make_discourse_client(g.interest)
            seen = set()
            page = 0
            while True:
                # https://docs.discourse.org/#tag/Groups/operation/listGroups
                page_groups = discourse.groups.json.get({'page': page}).get('groups', [])
                # stop on an empty page, or on a page with nothing new, in case the
                # endpoint ever ignores page
                if not page_groups or all(grp['name'] in seen for grp in page_groups):
                    break
                seen |= {grp['name'] for grp in page_groups}
                names |= {grp['name'] for grp in page_groups if not grp.get('automatic')}
                page += 1
        # the options are a convenience; the page still works with the names in the table
        except Exception as e:
            current_app.logger.warning(f'community_group_names(): could not get FSRC Community groups: {e}')
        g.communitygroupnames = sorted(names, key=str.lower)
    return g.communitygroupnames

def _dependent_names(formdata):
    '''
    dependent group names from the form

    :param formdata: editor form data, with 'dependents' {'groupname': 'name1, name2'}
    :return: list of group names
    '''
    value = formdata.get('dependents') or ''
    if isinstance(value, dict):
        value = value.get('groupname') or ''
    return [name.strip() for name in value.split(SEPARATOR.strip()) if name.strip()]

class DependentGroupsPicker(DteDbOptionsPickerBase):
    '''
    multi-select of a dependency's dependent groups, from the FSRC Community's group names
    '''
    def __init__(self):
        super().__init__(
            tablemodel=CommunityGroupDependency,
            labelfield='groupname',
            valuefield='groupname',
            formfield='dependents',
            dbfield='dependents',
            searchbox=True,
        )

    def get(self, dbrow_or_id):
        dbrow = self.get_dbrow(dbrow_or_id)
        names = sorted((dep.groupname for dep in dbrow.dependents), key=str.lower)
        return {'groupname': SEPARATOR.join(names)}

    def set(self, formrow):
        # replaces the dependency's rows; the old ones are deleted as orphans
        return [CommunityGroupDependent(groupname=name) for name in _dependent_names(formrow)]

    def options(self):
        return [{'label': name, 'value': name} for name in community_group_names()]

    def col_options(self):
        col = {}
        col['type'] = 'select2'
        col['onFocus'] = 'focus'
        col['opts'] = {'minimumResultsForSearch': 0 if self.searchbox else 'Infinity',
                       'multiple': True}
        col['separator'] = SEPARATOR
        return col

def communitygroupdependency_validate(action, formdata):
    '''
    check the required group and dependent groups are group names, the required group
    has no other row, and isn't one of its own dependent groups

    An edit can't change the required group (#766): the dependent groups' syncs would
    remove everyone not in the new group. The form disables the field on edit; this
    refuses a request that changes it anyway

    :param action: editor action, e.g. 'create', 'edit'
    :param formdata: editor form data
    :return: [{'name': field, 'status': message}, ...]
    '''
    results = []
    if action not in ('create', 'edit'):
        return results

    required = (formdata.get('requiredgroup') or '').strip()
    if not fullmatch(COMMUNITYGROUP_NAME_REGEX, required):
        results.append({'name': 'requiredgroup', 'status': 'must be an FSRC Community group name'})
    else:
        other = CommunityGroupDependency.query.filter_by(interest=localinterest(), requiredgroup=required).one_or_none()
        # an edit's url ends with the row's id
        thisid = request.view_args.get('thisid') if request.view_args else None
        if other and str(other.id) != str(thisid):
            results.append({'name': 'requiredgroup',
                            'status': f'{required} already has a row; add these groups to that row'})
        elif action == 'edit' and thisid:
            stored = CommunityGroupDependency.query.filter_by(interest=localinterest(), id=thisid).one_or_none()
            if stored and stored.requiredgroup != required:
                results.append({'name': 'requiredgroup',
                                'status': f'can\'t be changed from {stored.requiredgroup}; '
                                          f'create a new row for {required}'})

    dependents = _dependent_names(formdata)
    if not dependents:
        results.append({'name': 'dependents.groupname', 'status': 'select at least one group'})
    elif any(not fullmatch(COMMUNITYGROUP_NAME_REGEX, name) for name in dependents):
        results.append({'name': 'dependents.groupname', 'status': 'must be FSRC Community group names'})
    elif required in dependents:
        results.append({'name': 'dependents.groupname', 'status': f'must not include {required} itself'})

    return results

communitygroupdependency_dbattrs = 'id,interest_id,requiredgroup,dependents'.split(',')
communitygroupdependency_formfields = 'rowid,interest_id,requiredgroup,dependents'.split(',')
communitygroupdependency_dbmapping = dict(zip(communitygroupdependency_dbattrs, communitygroupdependency_formfields))
communitygroupdependency_formmapping = dict(zip(communitygroupdependency_formfields, communitygroupdependency_dbattrs))
communitygroupdependency_dbmapping['requiredgroup'] = lambda formrow: (formrow['requiredgroup'] or '').strip()

communitygroupdependency_view = DbCrudApiInterestsRolePermissions(
    roles_accepted=[ROLE_SUPER_ADMIN],
    local_interest_model=LocalInterest,
    app=bp,  # use blueprint instead of app
    db=db,
    model=CommunityGroupDependency,
    version_id_col='version_id',  # optimistic concurrency control
    template='datatables.jinja2',
    templateargs={'adminguide': adminguide},
    pagename='Community Group Dependencies',
    endpoint='admin.communitygroupdependencies',
    endpointvalues={'interest': '<interest>'},
    rule='/<interest>/communitygroupdependencies',
    dbmapping=communitygroupdependency_dbmapping,
    formmapping=communitygroupdependency_formmapping,
    checkrequired=True,
    validate=communitygroupdependency_validate,
    clientcolumns=[
        {'data': 'requiredgroup', 'name': 'requiredgroup', 'label': 'Required Group',
         'className': 'field_req',
         'type': 'select2',
         'options': community_group_names,
         'opts': {'minimumResultsForSearch': 0, 'placeholder': '(select)'},
         'fieldInfo': 'FSRC Community group, e.g., club-members, whose members alone may be in the dependent groups. '
                      'Can\'t be changed once saved; for a different required group, create a new row',
         },
        {'data': 'dependents', 'name': 'dependents', 'label': 'Dependent Groups',
         'className': 'field_req',
         'fieldInfo': 'FSRC Community groups whose members must also be in the required group, or invited to it. '
                      'The required group\'s sync removes everyone else from these groups, and their own syncs '
                      'don\'t add them',
         '_treatment': {'relationship': {'optionspicker': DependentGroupsPicker()}},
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
communitygroupdependency_view.register()


##########################################################################################
# communitygroupremovals endpoint (#750)
###########################################################################################

def communitygroupremoval_validate(action, formdata):
    '''
    refuse create and edit, since the sync writes these records. They can only be deleted

    :param action: editor action, e.g. 'create', 'edit'
    :param formdata: editor form data
    :return: [{'name': field, 'status': message}, ...]
    '''
    if action in ('create', 'edit'):
        return [{'name': 'username', 'status': 'records can only be deleted'}]
    return []

communitygroupremoval_dbattrs = 'id,interest_id,username,groupname,requiredgroup,removed_on'.split(',')
communitygroupremoval_formfields = 'rowid,interest_id,username,groupname,requiredgroup,removed_on'.split(',')
communitygroupremoval_dbmapping = dict(zip(communitygroupremoval_dbattrs, communitygroupremoval_formfields))
communitygroupremoval_formmapping = dict(zip(communitygroupremoval_formfields, communitygroupremoval_dbattrs))
communitygroupremoval_formmapping['removed_on'] = lambda dbrow: dbrow.removed_on.isoformat()

communitygroupremoval_view = DbCrudApiInterestsRolePermissions(
    roles_accepted=[ROLE_SUPER_ADMIN],
    local_interest_model=LocalInterest,
    app=bp,  # use blueprint instead of app
    db=db,
    model=CommunityGroupRemoval,
    version_id_col='version_id',  # optimistic concurrency control
    template='datatables.jinja2',
    templateargs={'adminguide': adminguide},
    pagename='Community Group Removals',
    endpoint='admin.communitygroupremovals',
    endpointvalues={'interest': '<interest>'},
    rule='/<interest>/communitygroupremovals',
    dbmapping=communitygroupremoval_dbmapping,
    formmapping=communitygroupremoval_formmapping,
    validate=communitygroupremoval_validate,
    clientcolumns=[
        {'data': 'username', 'name': 'username', 'label': 'Username', 'type': 'readonly'},
        {'data': 'groupname', 'name': 'groupname', 'label': 'Removed From', 'type': 'readonly'},
        {'data': 'requiredgroup', 'name': 'requiredgroup', 'label': 'Not In', 'type': 'readonly'},
        {'data': 'removed_on', 'name': 'removed_on', 'label': 'Date', 'type': 'readonly'},
    ],
    servercolumns=None,  # not server side
    idSrc='rowid',
    buttons=['remove'],
    dtoptions={
        'scrollCollapse': True,
        'scrollX': True,
        'scrollXInner': "100%",
        'scrollY': True,
    },
)
communitygroupremoval_view.register()
