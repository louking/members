'''
models - database models for application
===========================================
'''

# standard
from datetime import datetime
from collections import OrderedDict
from pathlib import Path

# pypi
from flask import g
from sqlalchemy import text
from sqlalchemy.schema import FetchedValue
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy import func

# home grown
# need to use a single SQLAlchemy() instance, so pull from loutilities.user.model
from loutilities.user.model import db, LocalUserMixin, ManageLocalTables, EMAIL_LEN
from loutilities.user.tablefiles import FilesMixin

# set up database - SQLAlchemy() must be done after app.config SQLALCHEMY_* assignments
Table = db.Table
Index = db.Index
Column = db.Column
Integer = db.Integer
Float = db.Float
Boolean = db.Boolean
String = db.String
Text = db.Text
Date = db.Date
Time = db.Time
DateTime = db.DateTime
Sequence = db.Sequence
Enum = db.Enum
Interval = db.Interval
UniqueConstraint = db.UniqueConstraint
ForeignKey = db.ForeignKey
relationship = db.relationship
backref = db.backref
object_mapper = db.object_mapper
Base = db.Model

TASKTYPE_LEN = 64
POSITION_LEN = 64
TASKGROUP_LEN = 64
TASKFIELD_LEN = 64
TASKFIELDNAME_LEN = 16
DESCR_LEN = 512
DISPLAYLABEL_LEN = 64
DISPLAYVALUE_LEN = 1024
FIELDINFO_LEN = 128
FIELDOPTIONS_LEN = 2048
URL_LEN = 2047      # https://stackoverflow.com/questions/417142/what-is-the-maximum-length-of-a-url-in-different-browsers
DOY_LEN = 5         # mm-dd
TEMPLATENAME_LEN = 32
EMAIL_SUBJECT_LEN = 128
EMAIL_TEMPLATE_LEN=2048
SERVICE_LEN=32
SERVICE_ID_LEN=32
TITLE_LEN=128
TAG_LEN = 32
INVITE_KEY_LEN = 32 #uuid4.hex
TIME_LEN = 8
NAME_LEN = 128
GENDER_LEN = 16
MEMBERSHIP_ID_LEN = 24
MEMBER_ID_LEN = 24

usertaskgroup_table = Table('user_taskgroup', Base.metadata,
                       Column('user_id', Integer, ForeignKey('localuser.id')),
                       Column('taskgroup_id', Integer, ForeignKey('taskgroup.id')),
                       )

positiontaskgroup_table = Table('position_taskgroup', Base.metadata,
                       Column('position_id', Integer, ForeignKey('position.id')),
                       Column('taskgroup_id', Integer, ForeignKey('taskgroup.id')),
                       )

positionemailgroup_table = Table('position_emailgroup', Base.metadata,
                       Column('position_id', Integer, ForeignKey('position.id')),
                       Column('taskgroup_id', Integer, ForeignKey('taskgroup.id')),
                       )

# required access to systems, see #716 -- association tables only; System/SystemAccessLevel/
# AccessType classes themselves are defined after Position, near PositionAccessNotice
position_accesstype_table = Table('position_accesstype', Base.metadata,
                       Column('position_id', Integer, ForeignKey('position.id')),
                       Column('accesstype_id', Integer, ForeignKey('accesstype.id')),
                       )

position_directaccess_table = Table('position_directaccess', Base.metadata,
                       Column('position_id', Integer, ForeignKey('position.id')),
                       Column('systemaccesslevel_id', Integer, ForeignKey('systemaccesslevel.id')),
                       )

tasktaskgroup_table = Table('task_taskgroup', Base.metadata,
                       Column('task_id', Integer, ForeignKey('task.id')),
                       Column('taskgroup_id', Integer, ForeignKey('taskgroup.id')),
                       )

# taskfield_table = Table('task_taskfield', Base.metadata,
#                        Column('task_id', Integer, ForeignKey('task.id')),
#                        Column('taskfield_id', Integer, ForeignKey('taskfield.id')),
#                        )

# associate task / taskfield tables adding need attribute
NEED_REQUIRED = 'required'
NEED_ONE_OF   = 'oneof'
NEED_OPTIONAL = 'optional'
needs_all = [NEED_REQUIRED, NEED_ONE_OF, NEED_OPTIONAL]
class TaskTaskField(Base):
    __tablename__ = 'task_taskfield'
    task_id             = Column(Integer, ForeignKey('task.id'), primary_key=True)
    taskfield_id        = Column(Integer, ForeignKey('taskfield.id'), primary_key=True)
    need                = Column(Enum(*needs_all))
    task                = relationship('Task', back_populates='fields')
    taskfield           = relationship('TaskField', back_populates='tasks')

# copied by update_local_tables
class LocalUser(LocalUserMixin, Base):
    __tablename__ = 'localuser'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('users'))
    userpositions       = relationship('UserPosition', back_populates='user')
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

# note update_local_tables only copies Interests for current application (g.loutility)
CLUB_SERVICE_RUNSIGNUP = 'runsignup'
all_club_services = [CLUB_SERVICE_RUNSIGNUP]
class LocalInterest(Base):
    __tablename__ = 'localinterest'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer)
    # for leadership task, periodic task initial expiration
    initial_expiration  = Column(Date)
    # general purpose email from address, if not specified in EmailTemplate
    from_email          = Column(String(EMAIL_LEN))
    # for membership of club
    club_service        = Column(String(SERVICE_LEN))
    service_id          = Column(String(SERVICE_ID_LEN))
    # for g-suite file management
    gs_status_fdr       = Column(Text)
    gs_agenda_fdr       = Column(Text)
    gs_minutes_fdr      = Column(Text)

    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

DATE_UNIT_WEEKS = 'weeks'
DATE_UNIT_MONTHS = 'months'
DATE_UNIT_YEARS = 'years'
date_unit_all = (DATE_UNIT_WEEKS, DATE_UNIT_MONTHS, DATE_UNIT_YEARS)

class Task(Base):
    __tablename__ = 'task'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('tasks'))
    task                = Column(Text)
    description         = Column(Text)
    priority            = Column(Float)
    expirysoon          = Column(Integer)
    expirysoon_units    = Column(Enum(*date_unit_all), nullable=True)
    period              = Column(Integer)          # period or dateofyear, not both
    period_units        = Column(Enum(*date_unit_all), nullable=True)
    dateofyear          = Column(String(DOY_LEN))   # mm-dd
    expirystarts        = Column(Integer)          # only used if dateofyear specified
    expirystarts_units  = Column(Enum(*date_unit_all), nullable=True)
    isbyposition        = Column(Boolean)
    position_id         = Column(Integer, ForeignKey('position.id'))
    position            = relationship('Position', back_populates='positiontasks')
    isoptional          = Column(Boolean)
    fields              = relationship('TaskTaskField',
                                       back_populates='task')
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

# note InputType spans across Interests
# entries must be coordinated with code which supports each type
# types must be defined by editor as field type, e.g., see https://editor.datatables.net/reference/field/
# NOTE: if the text for any of these change or new ones are added, may need to update /static/admin/afterdatatables.js
INPUT_TYPE_CHECKBOX = 'checkbox'
INPUT_TYPE_RADIO = 'radio'
INPUT_TYPE_SELECT2 = 'select2'
INPUT_TYPE_TEXT = 'text'
INPUT_TYPE_TEXTAREA = 'textarea'
INPUT_TYPE_UPLOAD = 'upload'
INPUT_TYPE_DATE = 'datetime'
INPUT_TYPE_DISPLAY = 'display'
input_type_all = (INPUT_TYPE_CHECKBOX, INPUT_TYPE_RADIO, INPUT_TYPE_SELECT2,
                  INPUT_TYPE_TEXT, INPUT_TYPE_TEXTAREA, INPUT_TYPE_UPLOAD,
                  INPUT_TYPE_DATE, INPUT_TYPE_DISPLAY)
INPUT_VALUE_LEN = 4096
FIELDNAME_ARG = 'fieldname'

class TaskField(Base):
    __tablename__ = 'taskfield'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('taskfields'))
    taskfield           = Column(String(TASKFIELD_LEN))
    fieldname           = Column(String(TASKFIELDNAME_LEN))
    displaylabel        = Column(String(DISPLAYLABEL_LEN))
    inputtype           = Column(Enum(*input_type_all), nullable=True)
    # if inputtype == 'display' displayvalue must be set
    displayvalue        = Column(String(DISPLAYVALUE_LEN))
    fieldinfo           = Column(String(FIELDINFO_LEN))
    fieldoptions        = Column(String(FIELDOPTIONS_LEN))
    uploadurl           = Column(String(URL_LEN)) # (upload)
    priority            = Column(Float)
    override_completion = Column(Boolean) # (datetime) True means override TaskCompletion.completion
    tasks               = relationship('TaskTaskField',
                                       back_populates='taskfield')
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }


# https://blog.ramosly.com/sqlalchemy-orm-setting-up-self-referential-many-to-many-relationships-866c97d9308b
taskgroup_taskgroup_table = Table(
    'taskgroup_taskgroup', Base.metadata,
    Column('id', Integer, primary_key=True),
    Column('parent_id', Integer, ForeignKey('taskgroup.id')),
    Column('child_id', Integer, ForeignKey('taskgroup.id')),
)

class TaskGroup(Base):
    __tablename__ = 'taskgroup'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('taskgroups'))
    taskgroup           = Column(String(TASKGROUP_LEN))
    description         = Column(String(DESCR_LEN))
    parent_id           = Column(Integer, ForeignKey('taskgroup.id'))
    taskgroups          = relationship('TaskGroup',
                                       secondary=taskgroup_taskgroup_table,
                                       primaryjoin=id == taskgroup_taskgroup_table.c.child_id,
                                       secondaryjoin=id == taskgroup_taskgroup_table.c.parent_id,
                                       )

    tasks               = relationship('Task',
                                       secondary=tasktaskgroup_table,
                                       backref=backref('taskgroups'))
    users               = relationship('LocalUser',
                                       secondary=usertaskgroup_table,
                                       backref=backref('taskgroups'))
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

# obsolete
userposition_table = Table('user_position', Base.metadata,
                       Column('user_id', Integer, ForeignKey('localuser.id')),
                       Column('position_id', Integer, ForeignKey('position.id')),
                       )
# associate user / position tables adding startdate, finishdate attributes
class UserPosition(Base):
    __tablename__ = 'user_position_dates'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('userpositions'))
    user_id             = Column(Integer, ForeignKey('localuser.id'))
    user                = relationship('LocalUser', back_populates='userpositions')
    position_id         = Column(Integer, ForeignKey('position.id'))
    position            = relationship('Position', back_populates='userpositions')
    startdate           = Column(Date)
    finishdate          = Column(Date)
    qualifier           = Column(Text)  # e.g., interim
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class Position(Base):
    __tablename__ = 'position'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('positions'))
    position            = Column(String(POSITION_LEN))
    description         = Column(String(DESCR_LEN))
    is_active           = Column(Boolean, default=True)
    agendaheading_id    = Column(Integer, ForeignKey('agendaheading.id'))
    agendaheading       = relationship('AgendaHeading', backref=backref('positions'))
    userpositions       = relationship('UserPosition', back_populates='position')
    positiontasks       = relationship('Task', back_populates='position')
    # users               = relationship('LocalUser',
    #                                    secondary=userposition_table,
    #                                    backref=backref('positions'))
    taskgroups          = relationship('TaskGroup',
                                       secondary=positiontaskgroup_table,
                                       backref=backref('positions'))
    emailgroups         = relationship('TaskGroup',
                                       secondary=positionemailgroup_table,
                                       backref=backref('positionemailgroups'))
    # required access to systems, see #716: accesstypes are bundled requirements shared by
    # several positions, direct_access is for one-off requirements not worth bundling into
    # an AccessType. A position's effective required access is the union of both --
    # see organization_access.compute_required_access()
    accesstypes         = relationship('AccessType',
                                       secondary=position_accesstype_table,
                                       backref=backref('positions'))
    direct_access       = relationship('SystemAccessLevel',
                                       secondary=position_directaccess_table,
                                       backref=backref('directpositions'))
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

# systems (and access to them) which positions may require, see #716
SYSTEM_LEN = 128
ACCESSLEVEL_LEN = 128
ACCESSTYPE_LEN = 128

accesstype_systemaccesslevel_table = Table('accesstype_systemaccesslevel', Base.metadata,
                       Column('accesstype_id', Integer, ForeignKey('accesstype.id')),
                       Column('systemaccesslevel_id', Integer, ForeignKey('systemaccesslevel.id')),
                       )

class System(Base):
    '''
    a system (e.g., Google Workspace, MailChimp, Canva, steeplechasers.org, a
    RunSignUp race, membertility itself) which positions may require access to; see #716
    '''
    __tablename__ = 'system'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('systems'))
    name                = Column(String(SYSTEM_LEN))
    # stable machine identifier used by the bootstrap CSVs (bundles.csv, the access-report
    # --actual-csv), so imports aren't tied to the display name -- unique within an interest,
    # like name; see #716
    slug                = Column(String(SYSTEM_LEN))
    description         = Column(String(DESCR_LEN))
    is_active           = Column(Boolean, default=True)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class SystemAccessLevel(Base):
    '''
    a level of access within a System, e.g., membertility's several admin roles.
    Every System gets at least one level row, even systems with no real tiers
    (e.g. just "Access"), so the model doesn't have to branch on whether a
    system has levels

    interest_id is redundant with system.interest_id, but loutilities.user.tables.
    DbCrudApiInterestsRolePermissions.beforequery()/createrow() filter/stamp
    interest_id directly on the model being managed -- every other interest-scoped
    CRUD table in this app has its own interest_id for the same reason
    '''
    __tablename__ = 'systemaccesslevel'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('systemaccesslevels'))
    system_id           = Column(Integer, ForeignKey('system.id'))
    system              = relationship('System', backref=backref('accesslevels'))
    name                = Column(String(ACCESSLEVEL_LEN))
    # stable machine identifier used by the bootstrap CSVs, unique within its system
    # (not globally -- e.g. two different systems can each have an "admin" level); see #716
    slug                = Column(String(ACCESSLEVEL_LEN))
    description         = Column(String(DESCR_LEN))
    is_active           = Column(Boolean, default=True)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

    @property
    def label(self):
        '''"<system name>: <level name>", for use as labelfield in relationship pickers'''
        return f'{self.system.name}: {self.name}' if self.system else self.name

class AccessType(Base):
    '''
    a named bundle of (system, access level) pairs shared by several positions,
    e.g. "Race Director access" -- the convenience "class" from #716. Not the
    source of truth for a position's required access on its own: see
    Position.accesstypes / Position.direct_access
    '''
    __tablename__ = 'accesstype'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('accesstypes'))
    name                = Column(String(ACCESSTYPE_LEN))
    # stable machine identifier used by the bootstrap CSVs (bundles.csv, positions.csv),
    # unique within an interest, like System.slug/SystemAccessLevel.slug; see #716
    slug                = Column(String(ACCESSTYPE_LEN))
    description         = Column(String(DESCR_LEN))
    is_active           = Column(Boolean, default=True)
    access              = relationship('SystemAccessLevel',
                                       secondary=accesstype_systemaccesslevel_table,
                                       backref=backref('accesstypes'))
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

POSITIONACCESSNOTICE_ACTION_GRANT = 'grant'
POSITIONACCESSNOTICE_ACTION_REVOKE = 'revoke'
positionaccessnotice_actions = (POSITIONACCESSNOTICE_ACTION_GRANT, POSITIONACCESSNOTICE_ACTION_REVOKE)

class PositionAccessNotice(Base):
    '''
    checklist row: a user's required access to a system changed because of a
    position add/remove, and an admin needs to grant/revoke it in the real
    system; see #716. organization_access.sync_access_notices() doesn't
    re-create one of these while an equivalent row is still unresolved for
    the same (user, system, accesslevel, action)
    '''
    __tablename__ = 'positionaccessnotice'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('positionaccessnotices'))
    user_id             = Column(Integer, ForeignKey('localuser.id'))
    user                = relationship('LocalUser', foreign_keys=[user_id], backref=backref('positionaccessnotices'))
    system_id           = Column(Integer, ForeignKey('system.id'))
    system              = relationship('System')
    accesslevel_id      = Column(Integer, ForeignKey('systemaccesslevel.id'))
    accesslevel         = relationship('SystemAccessLevel')
    action              = Column(Enum(*positionaccessnotice_actions), nullable=False)
    reason_position_id  = Column(Integer, ForeignKey('position.id'))
    reason_position     = relationship('Position')
    effective_date      = Column(Date, nullable=False)
    detected_at         = Column(DateTime, nullable=False)
    resolved_at         = Column(DateTime)
    resolved_by_id      = Column(Integer, ForeignKey('localuser.id'))
    resolved_by         = relationship('LocalUser', foreign_keys=[resolved_by_id])
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class InputFieldData(Base):
    __tablename__ = 'inputfielddata'
    id                  = Column(Integer(), primary_key=True)
    field_id            = Column(Integer, ForeignKey('taskfield.id'))
    field               = relationship('TaskField', backref=backref('inputdata'))
    taskcompletion_id   = Column(Integer, ForeignKey('taskcompletion.id'))
    taskcompletion      = relationship('TaskCompletion', backref=backref('inputdata'))
    value               = Column(String(INPUT_VALUE_LEN))

class TaskCompletion(Base):
    __tablename__ = 'taskcompletion'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('taskcompletions'))
    user_id             = Column(Integer, ForeignKey('localuser.id'))
    user                = relationship('LocalUser', backref=backref('taskscompleted'))
    position_id         = Column(Integer, ForeignKey('position.id'))
    position            = relationship('Position', backref=backref('taskscompleted'))
    task_id             = Column(Integer, ForeignKey('task.id'))
    task                = relationship('Task', backref=backref('taskcompletions'))
    completion          = Column(DateTime)
    # track last update
    update_time         = Column(DateTime)
    updated_by          = Column(Integer)   # localuser.id
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

    # lookups by task_id, position_id need to be fast
    __table_args__ = (
        Index('taskcompletion_taskid_positionid_idx', task_id, position_id),
        Index('taskcompletion_taskid_localuserid_idx', task_id, user_id),
    )

class Files(Base, FilesMixin):
    __tablename__ = 'files'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship("LocalInterest")
    taskcompletion_id   = Column(Integer, ForeignKey('taskcompletion.id'))
    taskcompletion      = relationship("TaskCompletion")

class EmailTemplate(Base):
    __tablename__ = 'emailtemplate'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('emailtemplates'))
    templatename        = Column(String(TEMPLATENAME_LEN))
    from_email          = Column(String(EMAIL_LEN))
    subject             = Column(String(EMAIL_SUBJECT_LEN))
    template            = Column(String(EMAIL_TEMPLATE_LEN))
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class DocTemplate(Base):
    __tablename__ = 'doctemplate'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('doctemplates'))
    templatename        = Column(String(TEMPLATENAME_LEN))
    template            = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class Meeting(Base):
    __tablename__ = 'meeting'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('meetings'))
    organizer_id        = Column(Integer, ForeignKey('localuser.id'))
    organizer           = relationship('LocalUser', backref=backref('meetings'))
    purpose             = Column(String(DESCR_LEN))
    date                = Column(Date)
    time                = Column(Text)
    location            = Column(Text)
    show_actions_since  = Column(Date)
    # gs_ are google fileids if configured to save in g suite
    gs_status           = Column(Text)
    gs_agenda           = Column(Text)
    gs_minutes          = Column(Text)
    # keep track of last time status generated
    last_status_gen     = Column(DateTime)
    # meetingtype defines options and other attributes for the meeting
    meetingtype_id      = Column(Integer, ForeignKey('meetingtype.id'))
    meetingtype         = relationship('MeetingType', backref=backref('meetings'))

    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

    def has_meeting_option(self, option):
        """return True if meeting.meetingtype has option"""
        return option in self.meetingtype.options.split(MEETING_OPTION_SEPARATOR)

    def has_renew_option(self, option):
        """return True if meeting.meetingtype has option"""
        return option in self.meetingtype.renewoptions.split(MEETING_OPTION_SEPARATOR)

    def has_button(self, button):
        """return True if meeting.meetingtype has buttonoption"""
        return button in self.meetingtype.buttonoptions.split(MEETING_OPTION_SEPARATOR)


# https://blog.ramosly.com/sqlalchemy-orm-setting-up-self-referential-many-to-many-relationships-866c97d9308b
meetingtype_meetingtype_table = Table(
    'meetingtype_meetingtype', Base.metadata,
    Column('id', Integer, primary_key=True),
    Column('left_id', Integer, ForeignKey('meetingtype.id')),
    Column('right_id', Integer, ForeignKey('meetingtype.id')),
)

MEETING_OPTION_SEPARATOR = ', '
MEETING_OPTION_RSVP = 'rsvp_required'
MEETING_OPTION_TIME = 'time_required'
MEETING_OPTION_LOCATION = 'location_required'
MEETING_OPTION_HASSTATUSREPORTS = 'has_status_reports'
MEETING_OPTION_HASDISCUSSIONS = 'has_discussions'
MEETING_OPTION_HASMOTIONS = 'has_motions'
MEETING_OPTION_SHOWACTIONITEMS = 'show_action_items'
MEETING_OPTION_ONLINEMOTIONS = 'allow_online_motions'
MEETING_OPTION_INPERSON = 'in_person'
MEETING_OPTION_VIRTUAL = 'virtual'
MEETING_OPTIONS = OrderedDict([
    (MEETING_OPTION_RSVP, 'RSVP Required'),
    (MEETING_OPTION_INPERSON, 'In Person'),
    (MEETING_OPTION_VIRTUAL, 'Virtual'),
    (MEETING_OPTION_TIME, 'Time Required'),
    (MEETING_OPTION_LOCATION, 'Location Required'),
    (MEETING_OPTION_SHOWACTIONITEMS, 'Show Action Items'),
    (MEETING_OPTION_HASSTATUSREPORTS, 'Has Status Reports'),
    (MEETING_OPTION_HASDISCUSSIONS, 'Has Discussions'),
    (MEETING_OPTION_HASMOTIONS, 'Has Motions'),
    (MEETING_OPTION_ONLINEMOTIONS, 'Allow Online Motion/Votes'),
])

MEETING_RENEW_RESETACTIONDATE = 'show_actions_since_last'
MEETING_RENEW_COPYINVITEEMAIL = 'copy_invite_email'
MEETING_RENEW_COPYREMINDEREMAIL = 'copy_reminder_email'
MEETING_RENEW_COPYAGENDASUMMARY = 'copy_agenda_summary'
MEETING_RENEW_COPYAGENDADISCUSSION = 'copy_agenda_discussion'
MEETING_RENEW_OPTIONS = [
    {'value': MEETING_RENEW_RESETACTIONDATE, 'label': 'Show Actions Since Last Meeting',
     'attr': {'title': 'show actions since will be set to date of last meeting'}},
    {'value': MEETING_RENEW_COPYINVITEEMAIL, 'label': 'Copy Invite Email',
     'attr': {'title': 'email text from invite will be copied'}},
    {'value': MEETING_RENEW_COPYREMINDEREMAIL, 'label': 'Copy Reminder Email',
     'attr': {'title': 'email text from reminder will be copied'}},
    {'value': MEETING_RENEW_COPYAGENDASUMMARY, 'label': 'Copy Agenda Summary',
     'attr': {'title': 'agenda titles and summary will be copied'}},
    {'value': MEETING_RENEW_COPYAGENDADISCUSSION, 'label': 'Copy Agenda Discussion',
     'attr': {'title': 'agenda titles and discussion will be copied'}},
]
class MeetingType(Base):
    __tablename__ = 'meetingtype'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('meetingtypes'))

    order               = Column(Integer)
    meetingtype         = Column(Text)
    options             = Column(Text)  # see MEETING_OPTIONS
    buttonoptions       = Column(Text)  # see MEETING_BUTTON_OPTIONS in meetings_admin.py
    meetingwording      = Column(Text)
    statusreportwording = Column(Text)
    invitewording       = Column(Text)
    autoagendatitle     = Column(Text)
    renewoptions        = Column(Text)

    peermeetingtypes    = relationship('MeetingType',
                                       secondary=meetingtype_meetingtype_table,
                                       primaryjoin=id == meetingtype_meetingtype_table.c.right_id,
                                       secondaryjoin=id == meetingtype_meetingtype_table.c.left_id,
                                       )

    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

INVITE_KEY_URLARG = 'invitekey'

INVITE_RESPONSE_NO_RESPONSE = 'response pending'
INVITE_RESPONSE_ATTENDING = 'attending'
INVITE_RESPONSE_NOT_ATTENDING = 'not attending'
invite_response_all = [INVITE_RESPONSE_NO_RESPONSE, INVITE_RESPONSE_ATTENDING, INVITE_RESPONSE_NOT_ATTENDING]

INVITE_ATTENDANCE_IN_PERSON = 'in person'
INVITE_ATTENDANCE_VIRTUAL = 'virtual'
invite_attend_type_all = [INVITE_ATTENDANCE_IN_PERSON, INVITE_ATTENDANCE_VIRTUAL]
invite_opt2attend = OrderedDict([
    (MEETING_OPTION_INPERSON, INVITE_ATTENDANCE_IN_PERSON),
    (MEETING_OPTION_VIRTUAL, INVITE_ATTENDANCE_VIRTUAL),
])

class Invite(Base):
    __tablename__ = 'invite'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('invites'))
    user_id             = Column(Integer, ForeignKey('localuser.id'))
    user                = relationship('LocalUser', backref=backref('invites'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('invites'))
    # invitations for a meeting are all tied to the same agenda item for the meeting
    agendaitem_id       = Column(Integer, ForeignKey('agendaitem.id'))
    agendaitem          = relationship('AgendaItem', backref=backref('invites'))
    invitekey           = Column(String(INVITE_KEY_LEN))
    response            = Column(Enum(*invite_response_all), default=INVITE_RESPONSE_NO_RESPONSE)
    attend_type         = Column(Enum(*invite_attend_type_all))
    attended            = Column(Boolean, default=False)
    activeinvite        = Column(Boolean, default=True)
    lastreminder        = Column(DateTime)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class DiscussionItem(Base):
    __tablename__ = 'discussionitem'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('discussionitems'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('discussionitems'))
    # position is empty / null for ad hoc member status report
    position_id         = Column(Integer, ForeignKey('position.id'))
    position            = relationship('Position', backref=backref('discussionitems'))
    discussiontitle     = Column(String(TITLE_LEN))
    # agenda item holds the content of this discussion
    agendaitem_id       = Column(Integer, ForeignKey('agendaitem.id'))
    agendaitem          = relationship('AgendaItem', backref=backref('discussionitem', uselist=False))
    statusreport_id     = Column(Integer, ForeignKey('statusreport.id'))
    statusreport        = relationship('StatusReport', backref=backref('discussionitems'))
    # track last update - https://docs.sqlalchemy.org/en/13/dialects/mysql.html#mysql-timestamp-onupdate
    update_time         = Column(DateTime,
                                 default=datetime.now,
                                 onupdate=datetime.now
                                 )
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class StatusReport(Base):
    __tablename__ = 'statusreport'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('statusreports'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('statusreports'))
    # position is empty / null for ad hoc member status report
    position_id         = Column(Integer, ForeignKey('position.id'))
    position            = relationship('Position', backref=backref('statusreports'))
    title               = Column(String(TITLE_LEN))
    statusreport        = Column(Text)
    # track last update - https://docs.sqlalchemy.org/en/13/dialects/mysql.html#mysql-timestamp-onupdate
    update_time         = Column(DateTime,
                                 default=datetime.now,
                                 onupdate=datetime.now
                                 )
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }
    # combo meeting_id, position_id must be unique (https://docs.sqlalchemy.org/en/13/orm/extensions/declarative/table_config.html)
    # note interest_id shouldn't be needed because meeting, invite, content should all be within same interest
    __table_args__ = (UniqueConstraint('meeting_id', 'position_id', name='uq_statusreport_meeting_position_1'),)

class MemberStatusReport(Base):
    __tablename__ = 'memberstatusreport'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('memberstatusreports'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('memberstatusreports'))
    invite_id           = Column(Integer, ForeignKey('invite.id'))
    invite              = relationship('Invite', backref=backref('memberstatusreports'))
    order               = Column(Integer)
    is_rsvp             = Column(Boolean, default=False)   # true means no status report or discussions
    content_id          = Column(Integer, ForeignKey('statusreport.id'))
    content             = relationship('StatusReport', backref=backref('memberstatusreports'), cascade='all, delete')
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }
    # combo meeting_id, invite_id, content_id must be unique (https://docs.sqlalchemy.org/en/13/orm/extensions/declarative/table_config.html)
    # note interest_id shouldn't be needed because meeting, invite, content should all be within same interest
    __table_args__ = (UniqueConstraint('meeting_id', 'invite_id', 'content_id', name='uq_memberstatusreport_meeting_invite_content_1'),)

# also accessed from "DiscussionItem" > "StatusReport"
class AgendaItem(Base):
    __tablename__ = 'agendaitem'
    id = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('agendaitems'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('agendaitems'))
    order               = Column(Integer)
    title               = Column(String(TITLE_LEN))
    agendaitem          = Column(Text)
    discussion          = Column(Text)
    is_attendee_only    = Column(Boolean, nullable=False, default=False)
    is_action_only      = Column(Boolean, nullable=False, default=False)
    statusreport_id     = Column(Integer, ForeignKey('statusreport.id'))
    statusreport        = relationship('StatusReport', backref=backref('agendaitems'))
    agendaheading_id    = Column(Integer, ForeignKey('agendaheading.id'))
    agendaheading       = relationship('AgendaHeading')
    is_hidden           = Column(Boolean, nullable=False, default=False)
    hidden_reason       = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

ACTION_STATUS_OPEN = 'open'
ACTION_STATUS_INPROGRESS = 'inprogress'
ACTION_STATUS_CLOSED   = 'closed'
action_all = [ACTION_STATUS_OPEN, ACTION_STATUS_INPROGRESS, ACTION_STATUS_CLOSED]
class ActionItem(Base):
    __tablename__ = 'actionitem'
    id = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('actionitems'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('actionitems'))
    agendaitem_id       = Column(Integer, ForeignKey('agendaitem.id'))
    agendaitem          = relationship('AgendaItem', backref=backref('actionitems'))
    order               = Column(Integer)
    assignee_id         = Column(Integer, ForeignKey('localuser.id'))
    assignee            = relationship('LocalUser', backref=backref('actionitems'))
    action              = Column(Text)
    status              = Column(Enum(*action_all))
    comments            = Column(Text)
    update_time         = Column(DateTime)
    updated_by          = Column(Integer)   # localuser.id
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

MOTION_STATUS_OPEN = 'open'
MOTION_STATUS_TABLED = 'tabled'
MOTION_STATUS_APPROVED = 'approved'
MOTION_STATUS_REJECTED = 'rejected'
motion_all = [MOTION_STATUS_OPEN, MOTION_STATUS_TABLED, MOTION_STATUS_APPROVED, MOTION_STATUS_REJECTED]
class Motion(Base):
    __tablename__ = 'motion'
    id = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('motions'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('motions'))
    agendaitem_id       = Column(Integer, ForeignKey('agendaitem.id'))
    agendaitem          = relationship('AgendaItem', backref=backref('motions'))
    motion              = Column(Text)
    mover_id            = Column(Integer, ForeignKey('localuser.id'))
    mover               = relationship('LocalUser', foreign_keys=[mover_id])
    seconder_id         = Column(Integer, ForeignKey('localuser.id'))
    seconder            = relationship('LocalUser', foreign_keys=[seconder_id])
    status              = Column(Enum(*motion_all))
    comments            = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

# used for url argument
MOTIONVOTE_KEY_URLARG = 'motionvotekey'

MOTIONVOTE_STATUS_APPROVED = 'approved'
MOTIONVOTE_STATUS_REJECTED = 'rejected'
MOTIONVOTE_STATUS_ABSTAINED = 'abstained'
MOTIONVOTE_STATUS_NOVOTE = 'novote'
motionvote_all = [MOTIONVOTE_STATUS_APPROVED, MOTIONVOTE_STATUS_REJECTED, MOTIONVOTE_STATUS_ABSTAINED, MOTIONVOTE_STATUS_NOVOTE]
class MotionVote(Base):
    __tablename__ = 'motionvote'
    id = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('motionvotes'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('motionvotes'))
    motion_id           = Column(Integer, ForeignKey('motion.id'))
    motion              = relationship('Motion', backref=backref('motionvotes'))
    user_id             = Column(Integer, ForeignKey('localuser.id'))
    user                = relationship('LocalUser', backref=backref('motionvotes'))
    vote                = Column(Enum(*motionvote_all))
    motionvotekey       = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class AgendaHeading(Base):
    __tablename__ = 'agendaheading'
    id = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('agendaheading'))
    heading             = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

# https://docs.sqlalchemy.org/en/13/orm/basic_relationships.html#many-to-many
positiontag_table = Table('position_tag', Base.metadata,
    Column( 'position_id', Integer, ForeignKey('position.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
localusertag_table = Table('localuser_tag', Base.metadata,
    Column( 'localuser_id', Integer, ForeignKey('localuser.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
meetingtag_table = Table('meeting_tag', Base.metadata,
    Column( 'meeting_id', Integer, ForeignKey('meeting.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
meetingvotetag_table = Table('meetingvote_tag', Base.metadata,
    Column( 'meeting_id', Integer, ForeignKey('meeting.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
meetingstatusreporttag_table = Table('meetingstatusreport_tag', Base.metadata,
    Column( 'meeting_id', Integer, ForeignKey('meeting.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
meetingtypeinvitetag_table = Table('meetingtypeinvite_tag', Base.metadata,
    Column( 'id', Integer, primary_key=True ),
    Column( 'meetingtype_id', Integer, ForeignKey('meetingtype.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
meetingtypevotetag_table = Table('meetingtypevote_tag', Base.metadata,
    Column( 'id', Integer, primary_key=True ),
    Column( 'meetingtype_id', Integer, ForeignKey('meetingtype.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
meetingtypestatusreporttag_table = Table('meetingtypestatusreport_tag', Base.metadata,
    Column( 'id', Integer, primary_key=True ),
    Column( 'meetingtype_id', Integer, ForeignKey('meetingtype.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
interestpublicpositionstag_table = Table('interestpublicpositions_tag', Base.metadata,
    Column( 'interest_id', Integer, ForeignKey('localinterest.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
interestmeetingtag_table = Table('interestmeeting_tag', Base.metadata,
    Column( 'interest_id', Integer, ForeignKey('localinterest.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )
interestmeetingvotetag_table = Table('interestmeetingvote_tag', Base.metadata,
    Column( 'interest_id', Integer, ForeignKey('localinterest.id' ) ),
    Column( 'tag_id', Integer, ForeignKey('tag.id' ), nullable=False ),
    )

class Tag(Base):
    __tablename__ =  'tag'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('tags'))
    tag                 = Column( String(TAG_LEN) )
    description         = Column( String(DESCR_LEN) )

    # tag attachments (https://docs.sqlalchemy.org/en/13/orm/basic_relationships.html#many-to-many)
    positions           = relationship( 'Position', secondary=positiontag_table, backref='tags', lazy=True )
    users               = relationship( 'LocalUser', secondary=localusertag_table, backref='tags', lazy=True )
    meetings            = relationship( 'Meeting', secondary=meetingtag_table, backref='tags', lazy=True )
    meetingvotes        = relationship( 'Meeting', secondary=meetingvotetag_table, backref='votetags', lazy=True )
    meetingstatusreports = relationship( 'Meeting', secondary=meetingstatusreporttag_table,
                                         backref='statusreporttags', lazy=True )
    meetingtypeinvites  = relationship( 'MeetingType', secondary=meetingtypeinvitetag_table, backref='invitetags', lazy=True )
    meetingtypevotes    = relationship( 'MeetingType', secondary=meetingtypevotetag_table, backref='votetags', lazy=True )
    meetingtypestatusreports = relationship( 'MeetingType', secondary=meetingtypestatusreporttag_table,
                                         backref='statusreporttags', lazy=True )
    interestpublicpositions = relationship( 'LocalInterest', secondary=interestpublicpositionstag_table, backref='interestpublicpositionstags', lazy=True )

    # interest attributes have defaults for these tags, which are used when setting up meetings
    # these two fields have been deprecated due to #378
    interestmeetings    = relationship( 'LocalInterest', secondary=interestmeetingtag_table, backref='interestmeetingtags', lazy=True )
    interestmeetingvotes= relationship( 'LocalInterest', secondary=interestmeetingvotetag_table, backref='interestmeetingvotetags', lazy=True )

    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

class Email(Base):
    __tablename__ =  'email'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('emails'))
    meeting_id          = Column(Integer, ForeignKey('meeting.id'))
    meeting             = relationship('Meeting', backref=backref('emails'))
    # type needs to be unique within interest, or if meeting specified unique within meeting
    type                = Column(Text)
    from_email          = Column(Text)
    subject             = Column(Text)
    message             = Column(Text)
    options             = Column(Text)
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

class Member(Base):
    __tablename__ =  'member'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('members'))
    svc_member_id       = Column(String(MEMBER_ID_LEN))
    family_name         = Column(String(NAME_LEN))
    given_name          = Column(String(NAME_LEN))
    middle_name         = Column(Text)
    gender              = Column(String(GENDER_LEN))
    dob                 = Column(Date)
    hometown            = Column(Text)
    email               = Column(Text)   

    # lookups by family_name, given_name, gender, dob need to be fast
    # note length is required for family_name, given_name, gender in order to create index
    __table_args__ = (Index('member_name_gender_dob_idx', family_name, given_name, gender, dob), 
                     Index('member_member_id', svc_member_id),
                    )

    # track last update - https://docs.sqlalchemy.org/en/13/dialects/mysql.html#mysql-timestamp-onupdate
    update_time         = Column(DateTime,
                                 default=datetime.now,
                                 onupdate=datetime.now
                                 )
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

class Membership(Base):
    __tablename__ =  'membership'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('memberships'))
    member_id           = Column(Integer, ForeignKey('member.id'))
    member              = relationship('Member', backref=backref('memberships'))
    memberdates_id      = Column(Integer, ForeignKey('memberdates.id'))
    memberdates         = relationship('MemberDates', backref=backref('memberships'))
    svc_member_id       = Column(Text)
    svc_membership_id   = Column(String(MEMBERSHIP_ID_LEN))
    membershiptype      = Column(Text)
    hometown            = Column(Text)
    email               = Column(Text)   
    start_date          = Column(Date)
    end_date            = Column(Date)
    primary             = Column(Boolean)
    last_modified       = Column(DateTime) # last time modified at service

    # lookups by svc_membership_id need to be fast
    # note length is required for svc_membership_id in order to create index
    __table_args__ = (Index('membership_svc_membership_id_idx', svc_membership_id), )

    # track last update - https://docs.sqlalchemy.org/en/13/dialects/mysql.html#mysql-timestamp-onupdate
    update_time         = Column(DateTime,
                                 default=datetime.now,
                                 onupdate=datetime.now
                                 )
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

class MemberAlias(Base):
    __tablename__ =  'memberalias'
    id            = Column( Integer, primary_key=True )
    interest_id   = Column(Integer, ForeignKey('localinterest.id'))
    interest      = relationship('LocalInterest', backref=backref('memberaliases'))
    member_id     = Column(Integer, ForeignKey('member.id'))
    member        = relationship('Member', backref=backref('memberalias', uselist=False))
    facebookalias = Column(Text)

    version_id    = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

class MemberDates(Base):
    __tablename__ =  'memberdates'
    id            = Column( Integer, primary_key=True )
    interest_id   = Column(Integer, ForeignKey('localinterest.id'))
    interest      = relationship('LocalInterest', backref=backref('memberdates'))
    member_id     = Column(Integer, ForeignKey('member.id'))
    member        = relationship('Member', backref=backref('memberdates'))
    start_date    = Column(Date)
    end_date      = Column(Date)

    version_id    = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col' : version_id
    }

class TableUpdateTime(Base):
    __tablename__ = 'tableupdatetime'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('tableupdatetimes'))
    tablename           = Column(Text)
    lastchecked         = Column(DateTime)

rt_config_openbehaviors = 'auto,open,closed'.split(',')
RT_CONFIG_OPEN_AUTO = 'auto'
class RacingTeamConfig(Base):
    __tablename__ = 'rt_config'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_configs'))
    openbehavior        = Column(Enum(*rt_config_openbehaviors))
    fromemail           = Column(Text)
    infoccemail         = Column(Text)
    applnccemail        = Column(Text)
    dateranges          = relationship("RacingTeamDateRange", back_populates="config")
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }
    
monthname = 'Jan,Feb,Mar,Apr,May,Jun,Jul,Aug,Sep,Oct,Nov,Dec'.split(',')
monthnum = range(1,13)
month2num = dict(zip(monthname, monthnum))
monthmaxdate = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
month2maxdate = dict(zip(monthname,monthmaxdate))
class RacingTeamDateRange(Base):
    __tablename__ = 'rt_daterange'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_dateranges'))
    rangename           = Column(Text)
    start_month         = Column(Enum(*monthname))
    start_date          = Column(Integer)
    end_month           = Column(Enum(*monthname))
    end_date            = Column(Integer)
    config_id           = Column(Integer, ForeignKey('rt_config.id'))
    config              = relationship("RacingTeamConfig", back_populates="dateranges")
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class RacingTeamMember(Base):
    __tablename__ = 'rt_member'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_members'))
    localuser_id        = Column(Integer, ForeignKey('localuser.id'))
    localuser           = relationship('LocalUser', backref=backref('rt_members'))
    gender              = Column(Text)
    dateofbirth         = Column(Date)
    is_active           = Column(Boolean, default=True)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class RacingTeamApplication(Base):
    __tablename__ = 'rt_application'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_applications'))
    logtime             = Column(DateTime)
    name                = Column(Text)
    gender              = Column(Text)
    dateofbirth         = Column(Date)
    email               = Column(Text)
    type                = Column(Text)
    comments            = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class RacingTeamInfo(Base):
    __tablename__ = 'rt_info'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_infos'))
    member_id           = Column(Integer, ForeignKey('rt_member.id'))
    member              = relationship('RacingTeamMember', backref=backref('racinginfos'))
    logtime             = Column(DateTime)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class RacingTeamResult(Base):
    __tablename__ = 'rt_result'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_results'))
    info_id             = Column(Integer, ForeignKey('rt_info.id'))
    info                = relationship('RacingTeamInfo', backref=backref('rt_result'), uselist=False)
    application_id      = Column(Integer, ForeignKey('rt_application.id'))
    application         = relationship('RacingTeamApplication', backref=backref('rt_results'))
    eventdate           = Column(Date)
    eventname           = Column(Text)
    location            = Column(Text)
    url                 = Column(Text)
    distance            = Column(Float)
    units               = Column(Enum('miles', 'km'))
    surface             = Column(Enum('road', 'track'))
    time                = Column(Text)
    age                 = Column(Integer)
    agegrade            = Column(Float)
    awards              = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }
    
class RacingTeamVolunteer(Base):
    __tablename__ = 'rt_volunteer'
    id                  = Column( Integer, primary_key=True )
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rt_volunteers'))
    info_id             = Column(Integer, ForeignKey('rt_info.id'))
    info                = relationship('RacingTeamInfo', backref=backref('rt_volunteer'), uselist=False)
    eventdate           = Column(Date)
    eventname           = Column(Text)
    hours               = Column(Float)
    comment             = Column(Text)
    version_id = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

class AwardsRace(Base):
    __tablename__ = 'awards_race'
    id          = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('awards_races'))
    # runsignup race id
    rsu_race_id = Column(Integer)
    name        = Column(Text)
    events = relationship('AwardsEvent', back_populates='race', cascade='all, delete')
    
    # track last update - https://docs.sqlalchemy.org/en/20/dialects/mysql.html#mysql-timestamp-onupdate
    update_time = Column(DateTime,
                         server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
                         server_onupdate=FetchedValue()
                         )

class AwardsEvent(Base):
    __tablename__ = 'awards_event'
    id          = Column(Integer(), primary_key=True)
    interest_id   = Column(Integer, ForeignKey('localinterest.id'))
    interest      = relationship('LocalInterest', backref=backref('awards_events'))

    race_id       = Column(Integer, ForeignKey('awards_race.id'))
    race          = relationship('AwardsRace', back_populates='events')
    rsu_event_id  = Column(Integer)  # runsignup event_id
    name          = Column(Text)
    date          = Column(Text)  # date of event, e.g. '2023-01-01'
    divisions     = relationship('AwardsDivision', back_populates='event', cascade='all, delete')
    
    # track last update - https://docs.sqlalchemy.org/en/20/dialects/mysql.html#mysql-timestamp-onupdate
    update_time = Column(DateTime,
                         server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
                         server_onupdate=FetchedValue()
                         )

    @hybrid_property
    def eventyear(self):
        return (self.date[0:4]+' ' if self.date else '') + self.name
    
    @eventyear.inplace.expression
    @classmethod
    def _eventyear_expression(cls):
        return (cls.date[0:4]+' ' if cls.date else '') + cls.name

class AwardsDivision(Base):
    __tablename__ = 'awards_div'
    id          = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('awards_divisions'))

    event_id = Column(Integer, ForeignKey('awards_event.id'))
    event = relationship('AwardsEvent', back_populates='divisions')
    
    rsu_div_id  = Column(Integer)  # race_division_id from runsignup
    priority    = Column(Integer)  # priority of division in awards
    
    name        = Column(Text)  # name for division, e.g. 'Male 40-49'
    shortname   = Column(Text)  # short name for division, e.g. 'M40-49'
    min_age     = Column(Integer)  # minimum age for division
    max_age     = Column(Integer)  # maximum age for division
    gender      = Column(Text)     # M, F, X (non-binary)
    num_awards  = Column(Integer)  # number of awards for this division, e.g. 3 for 1st, 2nd, 3rd
    # True if RunSignUp has auto_selection_criteria for this division (computes its own
    # placements); False if RunSignUp has none (e.g. a non-binary division -- gender='X' --
    # or any other division needing manual setup). Set fresh on every sync in
    # AwardRaceView.update_divisions() -- purely an admin-visibility/filter aid, not used to
    # decide what update_event_awards() auto-assigns (that stays scoped to gender=='X', the
    # only case members has an algorithm for). See #723.
    auto_placed = Column(Boolean)

    awardees    = relationship('AwardsAwardee', back_populates='div', cascade='all, delete')
    
    # track last update - https://docs.sqlalchemy.org/en/20/dialects/mysql.html#mysql-timestamp-onupdate
    update_time = Column(DateTime,
                         server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
                         server_onupdate=FetchedValue()
                         )

class AwardsAwardee(Base):
    __tablename__ = 'awards_awardee'
    id          = Column(Integer(), primary_key=True)
    interest_id    = Column(Integer, ForeignKey('localinterest.id'))
    interest       = relationship('LocalInterest', backref=backref('awards_awardees'))
    
    div_id         = Column(Integer, ForeignKey('awards_div.id'))
    div            = relationship('AwardsDivision', back_populates='awardees')
    event_id       = Column(Integer, ForeignKey('awards_event.id'))
    
    active         = Column(Boolean)  # True if award is active
    rsu_result_id  = Column(Integer)  # runsignup result_id for this awardee's result
    order          = Column(Integer)  # order within division, e.g. 1st, 2nd, 3rd
    awardee_name   = Column(Text)
    awardee_bib    = Column(Integer)
    picked_up      = Column(Boolean, default=False)
    notes          = Column(Text)
    
    prev_awardee_id = Column(Integer, ForeignKey('awards_awardee.id'))  # previous awardee for this division/order, if any
    # deliberately WITHOUT remote_side=[id]: SQLAlchemy then infers this relationship
    # backwards (ONETOMANY instead of the "correct" MANYTOONE) -- setting
    # new_awardee.prev_awardee = old_awardee actually persists old_awardee.prev_awardee_id =
    # new_awardee.id, on the *other* row. This looks wrong, but every current reader
    # (RaceAwardsApi.get()'s prev_picked_up flag, AwardPickUpApi.post()) only ever reads
    # .prev_awardee from the *current/active* row, which the reversed relationship resolves
    # correctly as "the row whose prev_awardee_id points at me" -- confirmed field-working
    # in production (the pickup-warning yellow cell). Adding remote_side=[id] "fixes" the
    # direction but silently breaks reads for every award pair already in the database,
    # since prev_awardee_id lives on the old row for all of them and there's no migration
    # to move it -- confirmed via a live repro (deploying the "fix" against data shaped like
    # existing production rows makes prev_awardee resolve to None instead of the old awardee).
    # Left as-is; don't "fix" this without a data migration to move prev_awardee_id to the
    # correct row for existing pairs first. See github.com/louking/members/issues/710.
    prev_awardee    = relationship('AwardsAwardee', uselist=False)
    
    # track last update - https://docs.sqlalchemy.org/en/20/dialects/mysql.html#mysql-timestamp-onupdate
    update_time = Column(DateTime,
                         server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
                         server_onupdate=FetchedValue()
                         )


class DiscourseReviewNotice(Base):
    '''
    tracks Discourse review-queue items already notified on, so
    community_review.check_pending_reviews() doesn't re-notify moderators on every
    run for the same item, but does re-notify (escalate) if still pending later
    '''
    __tablename__ = 'discoursereviewnotice'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('discoursereviewnotices'))
    category_id         = Column(Integer, nullable=False)
    reviewable_id       = Column(Integer, nullable=False)
    first_notified_at   = Column(DateTime, nullable=False)
    last_notified_at    = Column(DateTime, nullable=False)

    __table_args__ = (UniqueConstraint('interest_id', 'reviewable_id', name='uq_discoursereviewnotice_interest_reviewable'),)


class RsuClubSyncState(Base):
    '''
    tracks the highest RunSignup membership_id community.RsuClubNewMembersCommunitySyncManager
    has seen for a club and community group, so the next run only adds members whose
    membership_id is higher (#739)
    '''
    __tablename__ = 'rsuclubsyncstate'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('rsuclubsyncstates'))
    club_id             = Column(Integer, nullable=False)
    groupname           = Column(String(64), nullable=False)
    last_membership_id  = Column(Integer, nullable=False)
    # naive UTC; when the last successful run finished. Sets the
    # registered_after_timestamp filter and how long RunSignup has been failing
    last_checked_at     = Column(DateTime, nullable=False)
    # naive UTC; when a RunSignup outage was reported (command failed, so cron
    # mailed), so it is reported once; cleared by the next successful run (#757)
    failure_reported_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint('interest_id', 'club_id', 'groupname', name='uq_rsuclubsyncstate_interest_club_group'),)


class TrainingProgramSyncState(Base):
    '''
    FSRC Community sync state for a community group named by training programs (#740),
    see community_races. Kept by group, not by program, since the programs naming a
    group share its sync. Created by the first syncraces-new run for the group
    '''
    __tablename__ = 'trainingprogramsyncstate'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('trainingprogramsyncstates'))
    groupname           = Column(String(64), nullable=False)
    # the group's race, its latest event and that event's registration window (naive,
    # race local time), refreshed from RunSignup at regrefreshed_at (naive UTC)
    rsu_race_id         = Column(Integer, nullable=True)
    rsu_event_id        = Column(Integer, nullable=True)
    regopens            = Column(DateTime, nullable=True)
    regcloses           = Column(DateTime, nullable=True)
    regrefreshed_at     = Column(DateTime, nullable=True)
    # highest RunSignup registration_id syncraces-new has seen
    last_registration_id = Column(Integer, nullable=False)
    # naive UTC; when the last successful syncraces-new run finished, and when a
    # RunSignup outage was reported, see RsuClubSyncState
    last_checked_at     = Column(DateTime, nullable=False)
    failure_reported_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint('interest_id', 'groupname', name='uq_trainingprogramsyncstate_interest_group'),)


TRAININGPROGRAM_NAME_LEN = 128
TRAININGPROGRAM_GROUP_LEN = 64
# a training program's group must start with this, so it can't name a club, committee or position group
TRAININGPROGRAM_GROUP_PREFIX = 'train-'
# ...and mustn't end with this, the training group's moderators group, e.g., train-halfmara-mods
TRAININGPROGRAM_GROUP_MODS_SUFFIX = '-mods'
trainingprogram_openbehaviors = 'auto,open,closed'.split(',')
TRAININGPROGRAM_OPEN_AUTO = 'auto'
TRAININGPROGRAM_OPEN_OPEN = 'open'

class TrainingProgram(Base):
    '''
    a training program, set up as a RunSignup race. The coaching participant contacts
    page lists the open ones (#749): with openbehavior 'auto', from opendate through
    closedate; 'open' and 'closed' override the dates. Programs may share a race, e.g.,
    spring and fall seasons; a program's events are the race's events which start within
    its dates.

    A program with a communitygroup has the registrants of its race's latest event
    synced to that FSRC Community group (#740), see community_races. The programs
    naming a group must share one race, e.g., the seasons of one program, and the
    group's name must start with TRAININGPROGRAM_GROUP_PREFIX and not end with
    TRAININGPROGRAM_GROUP_MODS_SUFFIX. The sync doesn't use opendate or closedate.
    '''
    __tablename__ = 'trainingprogram'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('trainingprograms'))
    rsu_race_id         = Column(Integer, nullable=False)
    name                = Column(String(TRAININGPROGRAM_NAME_LEN), nullable=False)
    openbehavior        = Column(Enum(*trainingprogram_openbehaviors), nullable=False,
                                 default=TRAININGPROGRAM_OPEN_AUTO)
    opendate            = Column(Date, nullable=False)
    closedate           = Column(Date, nullable=False)
    # FSRC Community group to sync registrants to; None to not sync
    communitygroup      = Column(String(TRAININGPROGRAM_GROUP_LEN), nullable=True)
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }


COMMUNITYGROUP_LEN = 64

class CommunityGroupDependency(Base):
    '''
    an FSRC Community group whose membership other groups require (#750), e.g.,
    club-members. A member of a dependent group must also be a member of the
    required group, or have a pending invite to it. The required group's full sync
    removes everyone else from the dependent groups, and each dependent group's sync
    leaves them out, see community.CommunitySyncManager. A group which depends on
    two required groups is listed under both, and must be in both.
    '''
    __tablename__ = 'communitygroupdependency'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('communitygroupdependencies'))
    requiredgroup       = Column(String(COMMUNITYGROUP_LEN), nullable=False)
    dependents          = relationship('CommunityGroupDependent', backref='dependency',
                                       cascade='all, delete-orphan')
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

    __table_args__ = (UniqueConstraint('interest_id', 'requiredgroup',
                                       name='uq_communitygroupdependency_interest_requiredgroup'),)


class CommunityGroupDependent(Base):
    '''
    an FSRC Community group which requires membership in its CommunityGroupDependency's group (#750)
    '''
    __tablename__ = 'communitygroupdependent'
    id                  = Column(Integer(), primary_key=True)
    dependency_id       = Column(Integer, ForeignKey('communitygroupdependency.id'), nullable=False)
    groupname           = Column(String(COMMUNITYGROUP_LEN), nullable=False)


COMMUNITYUSERNAME_LEN = 64

class CommunityGroupRemoval(Base):
    '''
    someone a required group's sync removed from a dependent group (#750), kept so they
    can be added back when they qualify again, e.g., after they renew their club
    membership. Only useful for a group managed by hand, since a group with its own
    sync gets them back from that sync, which deletes the group's records. See
    community.CommunitySyncManager.
    '''
    __tablename__ = 'communitygroupremoval'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('communitygroupremovals'))
    groupname           = Column(String(COMMUNITYGROUP_LEN), nullable=False)
    # the group they weren't in
    requiredgroup       = Column(String(COMMUNITYGROUP_LEN), nullable=False)
    # FSRC Community (Discourse) user id; username is for display, as it was when removed
    community_user_id   = Column(Integer, nullable=False)
    username            = Column(String(COMMUNITYUSERNAME_LEN), nullable=False)
    removed_on          = Column(Date, nullable=False)
    version_id          = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {
        'version_id_col': version_id
    }

    __table_args__ = (UniqueConstraint('interest_id', 'groupname', 'community_user_id',
                                       name='uq_communitygroupremoval_interest_group_user'),)


# longest valid email address
COMMUNITYEMAIL_LEN = 254

class CommunityGroupLeftOut(Base):
    '''
    an email address a group's sync left out because it isn't in a group that one
    requires (#750). It isn't invited either, so this is how
    community_emails.AlternateEmailCommunitySyncManager finds the group when the address
    is added to an account, or its account gets into the required group (#742). Each full
    sync of the group replaces its entries.

    There's no unique constraint, since MySQL's collation would treat addresses which
    differ only by an accent as the same. COMMUNITY_LOCKFILE keeps writers apart.
    '''
    __tablename__ = 'communitygroupleftout'
    id                  = Column(Integer(), primary_key=True)
    interest_id         = Column(Integer, ForeignKey('localinterest.id'))
    interest            = relationship('LocalInterest', backref=backref('communitygroupleftouts'))
    groupname           = Column(String(COMMUNITYGROUP_LEN), nullable=False)
    # as returned by community.normalize_email()
    email               = Column(String(COMMUNITYEMAIL_LEN), nullable=False)
    # naive UTC; when a sync last left the address out
    updated_at          = Column(DateTime, nullable=False)


# supporting functions

# shares the 'community-locks' Docker volume (mounted at /locks in both the 'app' and
# 'crond' containers, see community.py's COMMUNITY_LOCKFILE) rather than a new volume --
# a separate file on the same volume, not the same lockfile as COMMUNITY_LOCKFILE, since
# this serializes an unrelated critical section (ManageLocalTables.update())
MANAGE_LOCAL_TABLES_LOCKFILE = str(Path('/locks') / 'managelocaltables.lock')

def update_local_tables():
    '''
    keep LocalUser table consistent with external db User table
    '''
    # lockfile serializes update() across concurrent callers sharing this volume: gunicorn
    # workers/threads calling this at boot (__init__.py) and admin userrole.py route
    # handlers running under GUNICORN_THREADS at request time. Without it, concurrent
    # callers can each find no existing localuser row for a new (user_id, interest_id) and
    # insert their own duplicate -- see louking/loutilities#104, louking/members#712.
    # appname needs to match Application.application
    localtables = ManageLocalTables(db, 'members', LocalUser, LocalInterest, hasuserinterest=True,
                                     lockfile=MANAGE_LOCAL_TABLES_LOCKFILE)
    localtables.update()

def localinterest_query_params():
    from loutilities.user.model import Interest
    interest = Interest.query.filter_by(interest=g.interest).one()
    localinterest = LocalInterest.query.filter_by(interest_id=interest.id).one()
    return {'interest': localinterest}

def localinterest_active_position_query_params():
    '''
    like localinterest_query_params(), but also restricts to active positions -- for
    Position relationship pickers where a disabled position shouldn't be newly
    selectable. Doesn't affect display of a position already selected on an existing
    row (loutilities.tables' relationship treatment reads the current value directly
    from the row, independent of this options query).
    '''
    params = localinterest_query_params()
    params['is_active'] = True
    return params

def localinterest_viafilter():
    from loutilities.user.model import Interest
    interest = Interest.query.filter_by(interest=g.interest).one()
    return {'interest_id': interest.id}


def gen_fieldname():
    # https://www.educative.io/edpresso/how-to-generate-a-random-string-in-python
    from random import choice
    from string import ascii_letters
    return ''.join(choice(ascii_letters) for i in range(TASKFIELDNAME_LEN))