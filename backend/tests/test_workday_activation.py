from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

from career_agent.workday_guard import WorkdayGuard


@pytest.mark.parametrize('location, source, active, method, status, allowed', [
    ('/Careers/login/ok', '/Careers/verifyEmail?ticket=fixture', True, 'GET', 303, True),
    ('/Careers/login/ok', '/Careers/login', True, 'GET', 303, False),
    ('/Careers/login/ok', '/Careers/verifyEmail?ticket=fixture', False, 'GET', 303, False),
    ('/Careers/login/ok', '/Careers/verifyEmail?ticket=fixture', True, 'POST', 303, False),
    ('/Careers/login/ok', '/Careers/verifyEmail?ticket=fixture', True, 'GET', 307, False),
    ('/Other/login/ok', '/Careers/verifyEmail?ticket=fixture', True, 'GET', 303, False),
    ('/Careers/login/ok/submit', '/Careers/verifyEmail?ticket=fixture', True, 'GET', 303, False),
    ('https://example.invalid/Careers/login/ok', '/Careers/verifyEmail?ticket=fixture', True, 'GET', 303, False),
])
def test_activation_landing_is_bound_to_the_expected_origin_and_site(location, source, active, method, status, allowed):
    origin = 'http://localhost'
    guard = WorkdayGuard.__new__(WorkdayGuard)
    guard.origin = urlsplit(origin)
    guard.site = 'Careers'
    guard.req = 'fixture'
    guard.locked = False
    guard.verifying_link = active
    guard.session = Mock()
    guard.check_redirect(dict(requestId='example', resourceType='Document', responseStatusCode=status,
                              request=dict(url=origin + source, method=method),
                              responseHeaders=[dict(name='Location', value=location)]))
    action = guard.session.send.call_args.args[0]
    assert action == ('Fetch.continueResponse' if allowed else 'Fetch.failRequest')
