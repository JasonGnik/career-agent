import pytest

from career_agent.finder.facts import job_families


@pytest.mark.parametrize('title, family', [
    ('Solution Architect', 'solutions_architect'),
    ('Solutions Architect', 'solutions_architect'),
    ('Applied AI Engineer', 'forward_deployed_engineer'),
    ('Forward Deployment AI Engineer', 'forward_deployed_engineer'),
    ('Forward-Deployed AI Engineer', 'forward_deployed_engineer'),
    ('Deployment Strategist', 'forward_deployed_engineer'),
    ('AI Solution Engineering Consultant', 'solutions_technical_consulting'),
    ('Customer Support Engineer', 'solutions_technical_consulting'),
    ('Technical Engagement Manager', 'technical_account_manager'),
    ('Technical Engagement / Account Manager', 'technical_account_manager'),
    ('Technical Account Manager', 'technical_account_manager'),
    ('Technical Program Manager, Customer Deployment', 'implementation_onboarding'),
    ('Onboarding Program Manager', 'implementation_onboarding'),
    ('Customer Onboarding Engineer', 'implementation_onboarding'),
    ('Program Manager, Customer Integrations', 'customer_success'),
    ('Technical Program Manager, Research', 'project_program_manager'),
    ('Project Manager, Internal Systems', 'project_program_manager'),
    ('Machine Learning Engineer', 'data_scientist_ml'),
    ('Software Engineer, Machine Learning', 'data_scientist_ml'),
    ('Software Engineer, Backend', 'software_engineer_backend'),
])
def test_specific_title_identifies_the_work(title, family):
    families = job_families(title)
    assert family in families
    if family == 'forward_deployed_engineer':
        assert 'data_scientist_ml' not in families
    if family in ('implementation_onboarding', 'customer_success'):
        assert 'project_program_manager' not in families


def test_applied_ai_distinguishes_customer_work_from_model_development():
    assert job_families('Applied AI Engineer', 'Train models and deploy AI agents for customers.') == (
        'forward_deployed_engineer',)
    assert job_families('Applied AI Engineer', 'Train and evaluate models for our search index.') == (
        'data_scientist_ml',)


def test_enablement_needs_evidence_of_training():
    assert job_families('Manager, AI Enablement') == ()
    assert job_families('Enablement Lead', 'Deliver training and facilitate workshops.') == (
        'learning_development_training',)
