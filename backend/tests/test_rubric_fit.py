"""The frozen posting keeps its IDs as each candidate's evidence changes."""
import pytest

from career_agent.rubrics.catalog import items_for
from career_agent.rubrics.fit import fit_for
from career_agent.rubrics.grader import score


def clause(name, quote=None):
    return dict(name=name, quote=quote or name)


def fact(fid, value, **extra):
    return dict(id=fid, key='skills.' + fid, value=value, quote=str(value)) | extra


@pytest.mark.parametrize('text', [
    'Travel percentage', 'Must be willing to travel', 'Work Authorization', 'authorized to work',
    'legally authorised', 'have a work permit', 'eligible to work', 'VISA', 'sponsorship',
    'Employer cannot sponsor', 'relocation', 'willing to relocate', 'US person', 'citizenship',
    'green card', 'security clearance', 'TS/SCI', 'Secret clearance', 'CPA license',
    'RN licence', 'PE license', "driver’s license", 'state license', 'license to practice',
    'pass a background check', 'drug testing', 'must be located in Maine', 'must commute to the office',
    'onsite presence', 'work on-site three days a week',
])
def test_eligibility_from_name_or_quote(text):
    for requirement in (clause(text, 'Required.'), clause('Eligibility', text)):
        fit = fit_for(dict(must=[requirement], nice=[], term=[]), [])
        row, = fit['criteria']['must']
        assert row['kind'] == 'logistics' and row['answered'] is False and row['fact_ids'] == []
        assert fit['logistics_missing'] == 1 and fit['skill_fraction'] is None


@pytest.mark.parametrize('text', [
    'PMP', 'AWS certification', 'Cisco cert', '3+ years of experience', "Bachelor's degree",
    'Spoken Spanish', 'Budget forecasting', 'Maintain software licenses', 'Coordinate travel arrangements',
    'Present a report to executive sponsors',
])
def test_tools_qualifications_and_job_activities_are_skills(text):
    fit = fit_for(dict(must=[clause(text)], nice=[], term=[]), [])
    assert fit['criteria']['must'][0]['kind'] == 'skill'
    assert fit['unsupported_skills'] == 1 and fit['skill_fraction'] == 0


def test_fit_gaps_and_document_points_use_different_denominators():
    criteria = dict(must=[clause('NetSuite', 'Experience using NetSuite for reporting'),
                          clause('Travel', 'Travel up to 25%'), clause('Work authorization'), clause('SQL')],
                    nice=[clause('NetSuite'), clause('SQL')],
                    term=[clause('NetSuite', 'SQL and NetSuite'), clause('SQL'), clause('travel')])
    facts = [fact('ledger', 'Maintained reporting tools.', quote='Used SQL for reporting.'),
             fact('negative', 'No NetSuite experience.'), fact('sql-key-only', 'other'),
             fact('unusable', 'NetSuite', confidence=.5), fact('obsolete', 'NetSuite', status='superseded'),
             fact('travel', False, key='application.answers.Are you willing to travel?')]
    fit = fit_for(criteria, facts)
    suite, travel, auth, sql = fit['criteria']['must']
    assert (suite['kind'], suite['evidence'], suite['fact_ids']) == ('skill', 'absent', [])
    assert travel['kind'] == auth['kind'] == 'logistics'
    assert travel['answered'] and travel['fact_ids'] == ['travel']
    assert not auth['answered'] and auth['fact_ids'] == []
    assert sql['evidence'] == 'present' and sql['fact_ids'] == ['ledger']
    assert fit['supported_skills'] == fit['unsupported_skills'] == 1 and fit['skill_fraction'] == .5
    assert fit['logistics_answered'] == fit['logistics_missing'] == 1
    for kind, fixed in (('resume', 28), ('cover', 22)):
        for profile, backed in ((facts, True), ([], False)):
            items = items_for(kind, criteria, profile)
            grade = score(kind, 'Skills\nSQL', 'Skills\nSQL', items, [], profile, [], job={})
            posting = {r['id']: r['possible'] for r in grade['items'] if 'posting_quote' in r}
            assert posting == ({'must.4': 4, 'nice.2': 1, 'term.2': 1} if backed else {})
            assert grade['possible'] == fixed + sum(posting.values())


def test_form_answers_distinguish_topic_license_country_and_unknowns():
    must = [clause(text) for text in ('Authorized to work in the US', 'Sponsorship in Canada', 'CPA license',
                                     'RN license', 'willing to relocate', 'Must be located in Maine')]
    facts = [fact('permit', False, key='application.work_authorization.United States'),
             fact('visa', True, key='application.visa_sponsorship.United States'),
             fact('nurse', 'Active RN license'), fact('move', 'unknown', key='preferences.relocation'),
             fact('home', 'Maine', key='identity.location')]
    fit = fit_for(dict(must=must, nice=[], term=[]), facts)
    assert [r['fact_ids'] for r in fit['criteria']['must']] == [['permit'], [], [], ['nurse'], [], ['home']]
    assert fit['logistics_answered'] == fit['logistics_missing'] == 3
    assert fit['skill_fraction'] is None


def test_duration_stopwords_and_whole_terms():
    criteria = dict(must=[clause('at least 5 years of SQL experience'), clause('SQL'), clause('Skills required')],
                    nice=[], term=[])
    facts = [fact('other', '6 years of NoSQL experience'), fact('brief', '1 year of SQL experience')]
    fit = fit_for(criteria, facts)
    assert [r['fact_ids'] for r in fit['criteria']['must']] == [[], ['brief'], []]
    assert fit_for(criteria, [fact('longer', '7 years of SQL experience')])['supported_skills'] == 2
