import pytest

from career_agent.finder.criteria import JobRecord
from career_agent.finder.duties import duties


def job(description):
    return JobRecord('Example', 'Lead', '', '', None, description, 'manual', 'example')


@pytest.mark.parametrize(('dimension', 'description', 'expected'), [
    ('direct_reports', 'Supervise a team of six nurses.', True),
    ('direct_reports', 'You have 4 direct reports.', True),
    ('direct_reports', 'Mentor staff and own the budget.', None),
    ('direct_reports', 'No prior experience managing staff required.', None),
    ('direct_reports', 'Individual contributor.', None),
    ('direct_reports', 'Individual contributor without a team.', False),
    ('direct_reports', 'You will not manage a team.', False),
    ('direct_reports', 'Direct reports: none.', False),
    ('direct_reports', 'No direct reports initially.', None),
    ('direct_reports', 'No direct reports. You supervise employees.', None),
    ('direct_reports', 'No direct reports but you manage a team.', None),
    ('direct_reports', 'Manage team schedules.', None),
    ('direct_reports', 'No people management experience required.', None),
    ('direct_reports', 'You will supervise 12 employees.', True),
    ('revenue_target', 'No quota caps.', None),
    ('daily_operations', 'Not responsible for operations software.', None),
    ('direct_reports', 'Your manager has no direct reports.', None),
    ('revenue_target', 'Carry a quarterly sales quota.', True),
    ('revenue_target', 'Own the annual revenue target.', True),
    ('revenue_target', 'Support revenue goals.', None),
    ('revenue_target', 'Quota-carrying experience preferred.', None),
    ('revenue_target', 'This is a non-quota-carrying role.', False),
    ('revenue_target', 'No sales quota. You own a revenue target.', None),
    ('daily_operations', 'Oversee day-to-day clinic operations.', True),
    ('daily_operations', 'You are not responsible for operations.', False),
    ('daily_operations', 'You won’t oversee daily operations.', False),
    ('daily_operations', 'May manage daily operations.', None),
    ('daily_operations', 'Collaborate with the operations team.', None),
    ('daily_operations', 'No responsibility for daily operations. Run daily operations.', None),
])
def test_duty(dimension, description, expected):
    (answer, explanation), = duties(job(description), [dimension])
    assert answer is expected
    assert explanation


def test_only_requested_duties_in_order():
    posting = job('No direct reports, but you oversee daily operations and own a revenue target.')
    assert duties(posting, []) == []
    requested = ['daily_operations', 'direct_reports', 'revenue_target']
    assert [answer for answer, _ in duties(posting, requested)] == [True, False, True]


def test_adjacent_exclusions_are_independent():
    posting = job('No direct reports and no revenue target.')
    answers = duties(posting, ['direct_reports', 'revenue_target', 'daily_operations'])
    assert [answer for answer, _ in answers] == [False, False, None]
