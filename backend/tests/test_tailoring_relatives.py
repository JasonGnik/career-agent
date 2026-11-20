"""Changing the voice of an embedded statement must keep its actor and patient."""
import pytest

from career_agent.tailoring_grounding import ground_qualification


@pytest.mark.parametrize('proposal,expected', [
    ('Filed the consent forms signed by the inspectors during onboarding.', True),
    ('Filed the consent forms signed by the supervisors during onboarding.', False),
    ('Signed the consent forms during onboarding.', False),
    ('Filed the consent forms signed by the inspectors during certification.', False),
    ('Filed the consent forms signed by the inspectors. I supervised onboarding.', False),
])
def test_secondary_actor_in_the_cited_work(proposal, expected):
    fact = dict(id='forms', key='experience.wind.bullet.1', status='active', confidence=1,
                value='Filed the consent forms that the inspectors signed during onboarding.')
    grounding = ground_qualification(proposal, [fact])
    assert grounding['grounded'] is expected, grounding['flags']
    if expected:
        assert all(claim['fact_ids'] == ['forms'] for claim in grounding['claims'])


@pytest.mark.parametrize('source,proposal,expected', [
    ('Published a handbook that nurses used during orientation.', 'Published a handbook.', True),
    ('Archived the permits that were signed by the inspectors.', 'Archived the permits signed by the inspectors.', True),
    ('Prepared a form that volunteers filled in.', 'Volunteers prepared a form.', False),
    ('Prepared a form that volunteers filled in.', 'Filled in a form.', False),
    ('Processed all receipts that arrived on Friday.', 'Processed all receipts.', False),
    ('Reduced errors that occurred during setup.', 'Reduced errors.', False),
    ('Tested 80% of the packages that arrived.', 'Tested 80% of the packages.', False),
    ('Planned to review records that included signatures.', 'Reviewed records.', False),
    ('Compiled arbitration documents that supervisors updated.', 'Compiled arbitration documents for supervisors.', False),
])
def test_restrictive_relative_can_only_qualify_completed_work(source, proposal, expected):
    row = dict(id='item', key='experience.wind.bullet.1', confidence=1, status='active', value=source)
    result = ground_qualification(proposal, [row])
    assert result['grounded'] is expected, result['flags']
