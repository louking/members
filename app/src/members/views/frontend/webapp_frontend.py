'''
webapp_frontend - web app manifests
=====================================

Lets a phone install a page as its own app, from Chrome's "Install" or Safari's
"Add to Home Screen". A page offers an install by linking to its manifest, see
templates/webapp.jinja2.

Each web app has its own id and scope, so a phone can have more than one installed.
The manifests are public: browsers fetch them without the login cookie, and they hold
nothing but names and urls.
'''

# pypi
from flask import g, url_for, abort, jsonify

# homegrown
from . import bp
from loutilities.user.model import Interest

# web apps, keyed by the name used in the manifest url
#   name, short_name: shown when installing, and under the home screen icon (short_name
#       should be 12 characters or fewer so it isn't cut off)
#   endpoint: start page
#   scope: endpoint and args for a page whose url, up to its last '/', is the app's scope
WEBAPPS = {
    'participants': {
        'name': 'Participant Contacts',
        'short_name': 'Participants',
        'endpoint': 'frontend.coachingparticipants',
    },
    'membertility': {
        'name': 'membertility',
        'short_name': 'membertility',
        'endpoint': 'admin.home',
    },
}


def webapp_manifest(webapp):
    '''
    build a web app manifest

    :param webapp: key in WEBAPPS
    :return: manifest dict
    '''
    app = WEBAPPS[webapp]
    start_url = url_for(app['endpoint'], interest=g.interest)
    # the scope is the start page's "folder", e.g., /fsrc/coaching/ for /fsrc/coaching/participants,
    # /admin/ for /admin/fsrc
    scope = start_url[:start_url.rindex('/') + 1]
    return {
        # id keeps apps on the same site separate when more than one is installed
        'id': start_url,
        'name': app['name'],
        'short_name': app['short_name'],
        'start_url': start_url,
        'scope': scope,
        'display': 'standalone',
        'background_color': '#ffffff',
        'theme_color': '#ffffff',
        'icons': [
            {'src': url_for('static', filename=f'icons/membertility-{size}.png'), 'sizes': f'{size}x{size}',
             'type': 'image/png'}
            for size in (192, 512)
        ],
    }


def manifest(webapp):
    if webapp not in WEBAPPS or not Interest.query.filter_by(interest=g.interest).one_or_none():
        abort(404)
    response = jsonify(webapp_manifest(webapp))
    response.mimetype = 'application/manifest+json'
    return response

bp.add_url_rule('/<interest>/webapp/<webapp>.webmanifest', view_func=manifest, endpoint='webappmanifest',
                methods=['GET'])
