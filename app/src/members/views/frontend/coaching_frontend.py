'''
coaching_frontend - views for training program coaches
=========================================================

Participant contacts page, see #749. Coaches see training program participants' phone
numbers and emergency contacts, fetched from RunSignUp when the page loads.

Requires login. Allowed for super admins and users who resolve to the
coaching.PARTICIPANT_CONTACTS_TAG tag, directly or through a current position.
'''

# pypi
from flask import render_template, request, current_app, abort, make_response
from flask.views import MethodView
from flask_security import current_user, auth_required

# homegrown
from . import bp
from ...helpers import localinterest, make_runsignup_fluent_client
from ...community import RsuResponseError
from ...coaching import (fetch_program_contacts, program_event_ids, can_view_participant_contacts,
                         open_programs)


class CoachingParticipants(MethodView):
    # a page navigated to directly, so redirect an unauthenticated user to the login page
    decorators = [auth_required()]

    def get(self):
        interest = localinterest()
        if not can_view_participant_contacts(current_user, interest):
            abort(403)

        programs = open_programs(interest)

        # program is selected by id; anything else falls back to the first program
        program = None
        program_id = request.args.get('program', '')
        if program_id.isdigit():
            program = next((p for p in programs if p.id == int(program_id)), None)
        if not program and programs:
            program = programs[0]

        participants = []
        error = None
        if program:
            try:
                rsu = make_runsignup_fluent_client()
                event_ids = program_event_ids(rsu, program)
                if event_ids:
                    participants = fetch_program_contacts(rsu, program.rsu_race_id, event_ids)
                else:
                    error = ('No RunSignUp event for this program starts between its open and close dates. '
                             'Ask the super admin to check the program\'s dates.')
            except RsuResponseError as e:
                current_app.logger.error(f'{self.__class__.__name__}: {e}')
                error = 'Could not get participants from RunSignUp. Try again in a few minutes.'

        response = make_response(render_template(
            'coaching-participants.jinja2',
            pagename='participant contacts',
            frontend_page=True,
            assets_js='frontend_js',
            assets_css='frontend_css',
            programs=programs,
            program=program,
            participants=participants,
            rsu_error=error,
        ))
        # participants' phone numbers: keep the page out of browser and proxy caches
        response.headers['Cache-Control'] = 'no-store'
        return response

bp.add_url_rule('/<interest>/coaching/participants', view_func=CoachingParticipants.as_view('coachingparticipants'),
                methods=['GET'])
