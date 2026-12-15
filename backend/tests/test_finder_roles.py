"""Synthetic title and responsibility fixtures only."""

import pytest

from career_agent.finder.roles import role_candidate, role_match, role_variants


@pytest.mark.parametrize(('target', 'title', 'exact', 'expected'), [
    ('Software Engineer', 'Senior Software Engineer', True, True),
    ('Software Engineer', 'Sr. SWE', False, True),
    ('Software Engineer', 'Full-stack Developer', False, True),
    ('Registered Nurse', 'RN – Outpatient', False, True),
    ('Product Manager', 'Manager, Product', False, True),
    ('Account Manager', 'Key Account Mgr', False, True),
    ('Dental Hygienist', 'Hygienist, Dental', False, True),
    ('Landscape Architect', 'Architect, Landscape', False, True),
    ('Campaign Manager', 'Marketing Campaign Manager', True, True),
    ('Software Engineer', 'Software Engineer Recruiter', True, False),
    ('Sales', 'Sales Operations Manager', True, False),
    ('Sales', 'Sales Engineer', True, False),
    ('Product Manager', 'Product Marketing Manager', False, False),
    ('Software Engineer', 'Mechanical Engineer', False, False),
    ('Product Manager', 'PM', False, None),
])
def test_synthetic_exact_keyword_comparison(target, title, exact, expected):
    assert (target.casefold() in title.casefold()) is exact
    decision, evidence = role_match(title, '', [target])
    assert decision is expected
    assert evidence.strip()
    assert role_candidate(title, [target]) is (expected is not False)


@pytest.mark.parametrize(('target', 'title'), [
    ('Product Manager', 'Project Manager'),
    ('Project Manager', 'Product Owner'),
    ('People Manager', 'Email Campaign Manager'),
    ('Campaign Manager', 'People Operations Lead'),
    ('Software Engineer', 'Civil Engineer'),
    ('Electrical Engineer', 'Backend Engineer'),
    ('Data Scientist', 'Talent Acquisition Partner, Data Science'),
    ('Sales Operations', 'Enterprise Account Executive'),
    ('Sales Representative', 'Sales Ops Analyst'),
    ('Account Manager', 'Accounting Manager'),
    ('Accountant', 'Strategic Account Manager'),
    ('Software Product Manager', 'Product Manager, Physical Goods'),
    ('Hardware Product Manager', 'SaaS Product Owner'),
])
def test_specific_conflicts(target, title):
    assert role_match(title, f'Work with the {target} team.', [target])[0] is False
    assert not role_candidate(title, [target])


@pytest.mark.parametrize(('title', 'description', 'target'), [
    ('PM', 'Own the product roadmap.', 'Product Manager'),
    ('PM', 'Manage project timelines.', 'Project Manager'),
    ('Growth Lead', 'Launch email campaigns.', 'Campaign Manager'),
    ('Team Lead', 'Coach 4 direct reports.', 'People Manager'),
    ('Builder', 'Build backend APIs.', 'Software Developer'),
    ('Product Manager', 'Define strategy for SaaS products.', 'Software Product Manager'),
])
def test_duties_resolve_uncertain_title(title, description, target):
    assert role_match(title, '', [target])[0] is None
    assert role_candidate(title, [target])
    assert role_match(title, description, [target])[0] is True


@pytest.mark.parametrize(('title', 'target'), [
    ('Engineer', 'Software Engineer'),
    ('Manager', 'Campaign Manager'),
    ('Backend Engineer', 'Frontend Developer'),
    ('PM', 'Project Manager'),
    ('', 'Analyst'),
    ('Data Analyst', 'Data Scientist'),
    ('Product Manager', 'Software Product Manager'),
    ('Analytics Lead', 'Business Analyst'),
    ('Project Manager', 'Manager'),
])
def test_uncertainty_stays_in_sourcing(title, target):
    assert role_match(title, f'Collaborate with a {target}.', [target])[0] is None
    assert role_candidate(title, [target])


def test_product_type_from_duties():
    targets = ['Digital Product Manager']
    assert role_match('Product Manager', 'Launch physical products.', targets)[0] is False
    mixed = 'Launch physical products and digital products.'
    assert role_match('Product Manager', mixed, targets)[0] is None


def test_negation_and_mixed_duties_are_not_positive_evidence():
    for description in ('You will not manage a team of five.',
                        'Manage a team of five and launch paid campaigns.'):
        assert role_match('Lead', description, ['People Manager'])[0] is None


def test_any_target_can_match_without_a_default():
    assert role_match('RN', '', [])[0] is None
    assert role_candidate('RN', [' '])
    for targets in (['Accountant', 'RN'], ['RN', 'Accountant']):
        assert role_match('Registered Nurse', '', targets)[0] is True
    for targets in (['Accountant', 'Nurse Practitioner'], ['Nurse Practitioner', 'Accountant']):
        assert role_match('RN', '', targets)[0] is None


def test_variants_preserve_order_and_custom_roles():
    targets = [' SWE ', 'swe', 'Underwater Welder', '']
    variants = role_variants(targets)
    assert variants[:2] == ['SWE', 'Underwater Welder']
    assert 'software developer' in variants
    assert len(variants) == len(set(map(str.casefold, variants)))
    assert role_variants([]) == []
    assert role_variants(['Underwater Welder']) == ['Underwater Welder']
    assert 'project manager' not in role_variants(['Product Manager'])
