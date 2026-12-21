import pytest

from career_agent.finder.affinity import TAXONOMY, affinity, close_families
from career_agent.finder.rule_profile import FAMILIES, Families


def test_every_picker_family_has_a_work_description():
    assert TAXONOMY.keys() == FAMILIES.keys()
    assert all(work.duties for work in TAXONOMY.values())


@pytest.mark.parametrize('family', [
    'marketing', 'software_engineer_backend', 'devops_sre', 'data_scientist_ml',
])
def test_broad_attributes_alone_do_not_imply_related_work(family):
    preferences = Families(wanted=['product_manager', 'forward_deployed_engineer', 'data_analyst'],
                           nearby=['solutions_architect', 'sales_engineer'])
    result = affinity({family}, preferences)
    assert result['tier'] == 'far'
    assert result['shared_duties'] == []


def test_similarity_depends_on_the_chosen_work_and_reports_the_closest_pair():
    matched = {'software_engineer_backend', 'customer_support'}
    accounts = Families(wanted=['implementation_onboarding'], nearby=['technical_account_manager'])
    assert affinity(matched, accounts) == {
        'tier': 'related', 'family': 'customer_support', 'nearest': 'technical_account_manager',
        'shared_duties': ['troubleshooting'], 'same_customer_facing': True, 'same_technical': True,
    }
    developer = affinity(matched, Families(wanted=['software_engineer_fullstack']))
    assert developer['tier'] == 'close'
    assert developer['family'] == 'software_engineer_backend'
    assert developer['shared_duties'] == ['apis', 'services']


def test_shared_duties_still_count_when_the_audience_or_technical_focus_changes():
    curriculum = Families(wanted=['curriculum_education_content'])
    assert affinity({'teaching_instruction'}, curriculum)['tier'] == 'related'
    assert affinity({'technical_writer'}, curriculum)['tier'] == 'related'
    assert affinity({'marketing'}, curriculum)['tier'] == 'far'
    assert affinity({'instructional_design'}, curriculum)['tier'] == 'related'


def test_affinity_requires_known_matches_and_positive_choices():
    assert affinity(set(), Families(wanted=['ux_design'])) is None
    assert affinity({'product_operations'}, Families(excluded=['product_manager'])) is None


def test_equal_affinities_prefer_wanted_then_a_stable_family_name():
    preferences = Families(wanted=['technical_account_manager', 'solutions_technical_consulting'],
                           nearby=['implementation_onboarding'])
    result = affinity({'customer_support', 'forward_deployed_engineer'}, preferences)
    assert result['nearest'] == 'solutions_technical_consulting'
    preferences.wanted.reverse()
    assert affinity({'forward_deployed_engineer', 'customer_support'}, preferences) == result


def test_close_families_requires_two_shared_duties():
    suggestions = close_families('project_program_manager')
    assert 'finance_accounting' not in suggestions
    assert 'healthcare_administration' not in suggestions
    assert 'solutions_architect' in close_families('forward_deployed_engineer')
