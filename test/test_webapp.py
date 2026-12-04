'''
tests for members.views.frontend.webapp_frontend web app manifests
'''

# pypi
import pytest
from flask import g

# homegrown
from members.views.frontend.webapp_frontend import webapp_manifest, WEBAPPS


@pytest.fixture
def routedapp(bareapp):
    # just the start page endpoints the manifests link to
    bareapp.add_url_rule('/<interest>/coaching/participants', endpoint='frontend.coachingparticipants')
    bareapp.add_url_rule('/admin/<interest>', endpoint='admin.home')
    return bareapp


@pytest.mark.parametrize('webapp, start_url, scope', [
    ('participants', '/fsrc/coaching/participants', '/fsrc/coaching/'),
    ('membertility', '/admin/fsrc', '/admin/'),
])
def test_webapp_manifest(routedapp, webapp, start_url, scope):
    with routedapp.test_request_context('/'):
        g.interest = 'fsrc'
        m = webapp_manifest(webapp)
    assert m['id'] == start_url
    assert m['start_url'] == start_url
    assert m['scope'] == scope
    assert m['start_url'].startswith(m['scope'])
    assert m['display'] == 'standalone'
    assert [i['sizes'] for i in m['icons']] == ['192x192', '512x512']


def test_webapp_ids_and_scopes_distinct(routedapp):
    with routedapp.test_request_context('/'):
        g.interest = 'fsrc'
        manifests = [webapp_manifest(w) for w in WEBAPPS]
    assert len({m['id'] for m in manifests}) == len(manifests)
    scopes = [m['scope'] for m in manifests]
    # neither app's scope contains the other's, so each app's pages belong to only one app
    assert not any(a != b and b.startswith(a) for a in scopes for b in scopes)


def test_short_names_fit_under_icon():
    assert all(len(w['short_name']) <= 12 for w in WEBAPPS.values())
