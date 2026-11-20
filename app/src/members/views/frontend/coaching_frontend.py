'''
coaching_frontend - views for training program coaches
=========================================================

Participant contacts demo, see #749. Public because it only shows canned demo data.
Once it shows real participants it needs login and a tag-based permission check.
'''

# pypi
from flask import render_template, request, send_file
from flask.views import MethodView
from slugify import slugify

# homegrown
from . import bp
from ...coaching import load_demo_participants, DEMO_PARTICIPANTS_FILE


class CoachingParticipantsDemo(MethodView):

    def get(self):
        programs = load_demo_participants()
        # the url carries a slug, not the program name: loutilities' register_group() click
        # handler rebuilds link query strings and doesn't decode '+' back to a space
        slugs = {slugify(p): p for p in programs}
        program = slugs.get(request.args.get('program'), next(iter(programs), None))
        return render_template(
            'coaching-participants.jinja2',
            pagename='participant contacts (demo)',
            frontend_page=True,
            assets_js='frontend_js',
            assets_css='frontend_css',
            programs=[{'name': p, 'slug': slugify(p)} for p in programs],
            program=program,
            participants=programs.get(program, []),
        )

bp.add_url_rule('/<interest>/coaching/participants', view_func=CoachingParticipantsDemo.as_view('coachingparticipants'),
                methods=['GET'])


class CoachingParticipantsDemoCsv(MethodView):

    def get(self):
        # the same file the demo page reads, for uploading to Google Sheets
        return send_file(DEMO_PARTICIPANTS_FILE, mimetype='text/csv', as_attachment=True,
                         download_name='coaching-demo-participants.csv')

bp.add_url_rule('/<interest>/coaching/participants.csv', view_func=CoachingParticipantsDemoCsv.as_view('coachingparticipantscsv'),
                methods=['GET'])
