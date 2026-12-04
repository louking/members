'''
blueprint for this folder
'''

from flask import Blueprint

bp = Blueprint('admin', __name__.split('.')[0], url_prefix='/admin', static_folder='static/admin', template_folder='templates/admin')

# common
from . import home
from . import local_user_interest
from . import files
from . import uploads
from . import sysinfo

# superadmin
from . import superadmin

# organization module
from . import organization_admin

# organization access module (systems/access types/checklist, see #716)
from . import access_admin

# meetings module
from . import meetings_admin
from . import meetings_member

# leadership task module
from . import leadership_tasks_admin
from . import leadership_tasks_member

# membership module
from . import membership_admin

# awards module
from . import awards_admin

# racingteam module
from . import racingteam_admin

# coaching module
from . import coaching_admin

