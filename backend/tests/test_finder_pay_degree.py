import pytest

from career_agent.finder.facts import credentials, pay_ceiling


@pytest.mark.parametrize('line', [
    'Educational reimbursement up to $10,000 per year',
    'We pay up to $20,000 in tuition assistance per year.',
    'Annual incentive bonus range $10k–$25k',
    'The annual benefits package is valued at $30,000.',
    'We invest $40,000 per year in professional development.',
])
def test_benefits_are_not_salary(line):
    assert pay_ceiling(None, line) is None
    assert pay_ceiling(None, f'{line}\n*Pay Range*\n\n$80,000 — $120,000 USD') == 120000


@pytest.mark.parametrize('text', [
    'Masters degree in computer science preferred',
    'Master’s degree in a related field',
    'Requirements\nMasters degree in computer science, a business domain preferred',
    'Required to travel. Master’s degree in engineering.',
    'Active member of a Masters program',
    'Requirements\n5 years of experience\nBenefits\nWe reimburse employees for a Masters program.',
    'Preferred qualifications\nMaster’s degree in mathematics',
])
def test_ambiguous_or_preferred_degree(text):
    assert 'degree' not in credentials(text)


@pytest.mark.parametrize('text', [
    '*Requirements and Qualifications*\n* Master’s degree in engineering',
    'Required qualifications:\nMasters degree in mathematics',
    'Candidates must have a master’s degree.',
    'Master’s degree in computer science required',
])
def test_required_degree(text):
    assert credentials(text)['degree'] == 'master'


def test_salary_followed_by_separate_benefits():
    assert pay_ceiling(None, 'Salary $70k and benefits') == 70000
    assert pay_ceiling(None, 'Salary $70k\n$5k annual bonus') == 70000
