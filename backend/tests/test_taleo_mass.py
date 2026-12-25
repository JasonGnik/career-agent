"""Synthetic Massachusetts account handshakes. No live service or real credentials."""
import base64
from pathlib import Path
import runpy
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from career_agent import gate_taleo as gate, taleo_mass as mass
from career_agent.generic_application import parse_deck_posting


HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'evals/readiness/gate_taleo.py'))
JOB = mass.HOST + '/careersection/ex/jobdetail.ftl?job=260000AA'
POSTING = parse_deck_posting(JOB)
EMAIL = 'candidate@example.invalid'
AUTH = 'mx.google.com; dkim=pass; dmarc=pass header.from=invalidemail.com'
CODE = 'test-only'


def message(name=EMAIL, sender=mass.SENDER, subject=mass.SUBJECT, auth=AUTH, host=mass.HOST, extra=''):
    html = f'<p>User Name: {name} Temporary Password: {CODE} {extra}</p><a href="{host}{mass.LOGIN}?lang=en">Log in</a>'
    return dict(mimeType='text/html', body=dict(data=base64.urlsafe_b64encode(html.encode()).decode()), headers=[
        dict(name='From', value=sender), dict(name='Subject', value=subject),
        dict(name='Authentication-Results', value=auth)])


def test_only_authenticated_registration_email_for_this_user():
    assert mass.temporary_password(message(), EMAIL) == CODE
    for change in (dict(name='other@example.invalid'), dict(sender='other@invalidemail.com'),
                   dict(subject='Password reset'), dict(auth='dkim=fail'), dict(host='https://other.taleo.net'),
                   dict(extra=f'User Name: {EMAIL} Temporary Password: another-example')):
        assert mass.temporary_password(message(**change), EMAIL) is None


def request(origin, target, fields):
    return SimpleNamespace(method='POST', url=mass.HOST + target, is_navigation_request=lambda: True,
                           frame=SimpleNamespace(parent_frame=None, url=mass.HOST + origin),
                           post_data=urlencode(fields, doseq=True),
                           headers={'content-type': 'application/x-www-form-urlencoded'})


@pytest.mark.parametrize('origin,target,fields', [
    ('/careersection/ex/jobapply.ftl?job=260000AA', gate.STATEMENT, dict(jsfCmdId=mass.AGREE)),
    (mass.LOGIN, gate.ACCESS + 'iamSecuredLogin.jss',
     {'jsfCmdId': gate.DIALOG + 'login-defaultCmd', gate.DIALOG + 'login-name1': EMAIL}),
    (mass.REGISTER, mass.CONFIRM, dict(jsfCmdId=mass.DEFAULT)),
    (mass.PASSWORD, gate.ACCESS + 'iamSecuredChangePassword.jss', {
        'jsfCmdId': mass.DEFAULT, **{gate.DIALOG + key: '' for key in ('oldPassword','newPassword1','confirmPassword1')}}),
    (mass.QUESTIONS, mass.RECOVERY + 'iamSecuredChangeQuestionAnswer.jss', {
        'jsfCmdId': mass.DEFAULT, **{gate.DIALOG + f'q-{i}-{key}': '' for i in (0, 1)
                                   for key in ('question','hiddenAnswer','answerConfirm')}}),
    (gate.FLOW, gate.FLOW, {'jsfCmdId': gate.CONTINUE, 'action': '', 'akAlertCmd': '',
                            'f-koq-1:questionNo': '1', 'f-koq-1-qr': '2'}),
    (gate.FLOW, gate.FLOW, {'jsfCmdId': gate.CONTINUE, 'action': '', 'akAlertCmd': '',
                            'f_education_Institution':'s', 'f_education_Program':'p', 'f_education_StudyLevel':'l'}),
])
def test_both_fences_allow_only_expected_masscareers_commands(origin, target, fields):
    fields = dict(fields, vmAction='', jsfCmdParams='')
    req = request(origin, target, fields)
    assert gate.allowed_write(req, POSTING, EMAIL)
    assert HARNESS['write'](req, JOB)
    for change in (dict(jsfCmdId='submit'), dict(jsfCmdId=[fields['jsfCmdId'], 'submit'])):
        req = request(origin, target, fields | change)
        assert not gate.allowed_write(req, POSTING, EMAIL)
        assert not HARNESS['write'](req, JOB)
    assert not gate.allowed_write(request(origin, target, dict(fields, action='submit')), POSTING, EMAIL)
