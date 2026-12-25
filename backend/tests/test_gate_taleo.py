"""Synthetic JSF requests only. Neither guard may authorize a final action."""
from pathlib import Path
import runpy
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from career_agent import gate_taleo as gate
from career_agent.generic_application import parse_deck_posting


HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'evals/readiness/gate_taleo.py'))
PUBLIC = f'https://{gate.HOST}{gate.PUBLIC}jobdetail.ftl?job=01234567'
ENTRY = PUBLIC.replace('jobdetail', 'jobapply')
JOB = parse_deck_posting(PUBLIC.replace('/200/', '/250/'))
EMAIL = 'candidate@example.invalid'
SECURE = f'https://{gate.HOST}{gate.ACCESS}iamSecuredLogin.jss'


def request(path, cmd, **kwargs):
    frame = SimpleNamespace(parent_frame=None, url=ENTRY)
    body = dict(jsfCmdId=cmd, vmAction='', action='', jsfCmdParams='', akAlertCmd='')
    return SimpleNamespace(method='POST', url='https://' + gate.HOST + path, frame=frame,
                           is_navigation_request=lambda: True, post_data=urlencode({**body, **kwargs}, doseq=True),
                           headers={'content-type': 'application/x-www-form-urlencoded'})


def check(req, expected):
    assert bool(gate.allowed_write(req, JOB, EMAIL)) == expected
    assert bool(HARNESS['write'](req, JOB.apply_url)) == expected


def test_section_binding_and_privacy():
    assert gate.same_job(ENTRY + '&lang=en', JOB)
    assert not gate.same_job(ENTRY.replace('/200/', '/250/'), JOB)
    assert not gate.same_job(ENTRY + '&job=999', JOB)
    assert not gate.requisition(parse_deck_posting(PUBLIC + '&job=567'))
    check(request(gate.FLOW, gate.ACCEPT), True)
    check(request(gate.FLOW, gate.ACCEPT + 'Submit'), False)


def test_step_save_not_final_and_no_alert_signups():
    controls = {'block_personal_info_FirstName': 'Example', 'block_personal_info_EmailAddress': EMAIL}
    check(request(gate.FLOW, gate.CONTINUE, **controls), True)
    for other in ({'sendMeJobs': 'Y'}, {'submit': '1'}, {'action': 'complete'}):
        check(request(gate.FLOW, gate.CONTINUE, **controls, **other), False)
    check(request(gate.FLOW, [gate.CONTINUE, 'submit'], **controls), False)
    check(request(gate.FLOW, 'submit', **controls), False)
    check(request(gate.FLOW, gate.CONTINUE), False)


def test_multipart_radio_and_resume_are_separate_steps():
    def make(parts):
        req = request(gate.FLOW, '')
        req.headers['content-type'] = 'multipart/form-data; boundary=test'
        req.post_data_buffer = (''.join(
            f'--test\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
            for k, v in parts) + '--test--\r\n').encode()
        return req
    prefix = 'a-ResumeParsingBlock-UploadResumeBlock-'
    parts = [(prefix + 'resumeUploadRadio', 'Y'), ('action', ''), ('jsfCmdParams', ''), ('vmAction', '')]
    check(make(parts + [('jsfCmdId', '')]), True)
    parts.append((prefix + 'ResumeUploadInputFile"; filename="resume.pdf', '%PDF-synthetic'))
    check(make(parts + [('jsfCmdId', gate.RESUME)]), True)
    check(make(parts + [('jsfCmdId', 'submit')]), False)
    check(make(parts + [('jsfCmdId', gate.RESUME), ('jsfCmdId', '')]), False)


@pytest.mark.parametrize('status,job,valid', [
    (302, ENTRY, True),
    (302, ENTRY.replace('01234567', '999'), False),
    (302, ENTRY.replace(gate.HOST, 'example.invalid'), False),
    (302, ENTRY + '&action=submit', False),
    (307, ENTRY, False),
    (308, ENTRY, False),
])
def test_no_replay_after_badly_compressed_redirect(status, job, valid):
    req = SimpleNamespace(method='POST', url=SECURE)
    target = SECURE.replace('iamSecuredLogin.jss', 'login.jsf?') + urlencode(dict(redirectionURI=job, securedLogin='true'))
    error = f"failed to decompress 'gzip' ← {status} - location: {target}"
    assert gate.redirect(error, req, JOB) == (target if valid else None)
