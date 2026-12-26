"""Job-country evidence must cover every advertised location before it scopes eligibility."""
import pytest

from career_agent.ats_locations import posting_country, posting_locations
from career_agent.ats_schema import ApplicationForm, FormField
from test_ats_forms import CASES, load_form


@pytest.mark.parametrize('path', CASES, ids=lambda f: f.stem)
def test_captured_posting_locations(path):
    expected = {
        'Ashby': '', 'notion': 'United States', 'openai': 'United States',
        'airbnb': 'Spain', 'reddit': 'Netherlands', 'stripe': 'United States',
        'leverdemo': 'United States', 'palantir': 'Singapore', 'spotify': 'United States',
    }
    _, _, form = load_form(path)
    assert form.locations
    assert posting_country(form) == expected[form.board]


def job_form(locations, country=''):
    authorization = FormField(id='auth', name='auth', label='Are you authorized to work in this country?',
                              type='boolean', raw_type='Boolean', required=True)
    return ApplicationForm(ats='ashby', board='fixture', job_id='1', title='Analyst',
                           country=country, locations=locations, apply_url='', source_url='', fields=[authorization])


@pytest.mark.parametrize(('locations', 'country', 'expected'), [
    (['San Francisco', 'New York, New York', 'Remote - USA'], '', 'United States'),
    (['Barcelona'], '', 'Spain'),
    (['42 Main Street, Seattle, WA 98101', 'Hybrid in New York City'], '', 'United States'),
    (['Chicago, IL 60601-0456', 'New York Office'], '', 'United States'),
    (['Washington D.C.', 'San Francisco, CA - US'], '', 'United States'),
    (['Remote - DC', 'Remote - SF Bay Area'], '', 'United States'),
    (['Toronto Office'], '', 'Canada'),
    (['Chicago, IL (strongly preferred), New York City, NY'], '', 'United States'),
    (['42 Main Street, Seattle, WA 98101', 'Toronto Office'], '', ''),
    (['42 Main Street, Seattle, WA 98101', 'Unknown Office'], '', ''),
    (['42 Main Street, Seattle, MA 98101'], '', ''),
    (['Toronto, Seattle, WA 98101'], '', ''),
    (['42 Toronto Office, Seattle, WA 98101'], '', ''),
    (['New York, DC 10001'], '', ''),
    (['San Francisco, CA - Canada'], '', ''),
    (['Hybrid in Toronto, New York, NY'], '', ''),
    (['Chicago, IL (preferred), London'], '', ''),
    (['San Francisco, CA, USA', 'New York, NY'], '', 'United States'),
    (['San Francisco', 'Barcelona'], '', ''),
    (['San Francisco / Barcelona'], '', ''),
    (['San Francisco, CA, Spain'], '', ''),
    (['San Francisco, Unknown Site'], '', ''),
    (['San Francisco', 'Unnamed outpost'], 'US', ''),
    (['San Francisco', 'Toronto'], 'US', ''),
    ([''], 'US', ''),
    (['Remote'], '', ''),
    (['CA'], '', ''),
    ([], '', ''),
    ([], 'SG', 'Singapore'),
])
def test_require_country_consensus_across_all_sites(locations, country, expected):
    assert posting_country(job_form(locations, country)) == expected


def test_unknown_greenhouse_office_cannot_be_discarded():
    payload = {'location': {'name': 'New York City'}, 'offices': [{'name': 'New York'}, {'name': 'Branch X'}]}
    sites = posting_locations('greenhouse', payload)
    assert sites == ['New York City', 'New York', 'Branch X']
    assert not posting_country(job_form(sites))


def test_country_scope_prevents_leaking_us_authorization_to_other_sites():
    from career_agent.ats_drafting import draft_form

    profile = {'work_authorization': {'US': True}}
    for sites, answer in [(['San Francisco', 'New York City'], 'Yes'), (['Barcelona'], None),
                          (['New York City', 'Barcelona'], None), (['Anywhere'], None)]:
        form = job_form(sites)
        drafted = draft_form(form, profile, {}, job={'country': posting_country(form)}).answers['auth']
        assert drafted.value == answer
        if answer is None:
            assert drafted.needs_review


def test_preparation_uses_posted_country_and_hands_consent_to_the_candidate(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from career_agent import ats_preparation
    from career_agent.applications import save_application_profile
    from test_applications import SCOPE, setup

    _, posting, form = load_form(next(p for p in CASES if p.name.startswith('reddit-')))
    sponsor = next(f for f in form.fields if 'sponsorship to work at Reddit' in f.label)
    consent = next(f for f in form.fields if 'Candidate Privacy Policy' in f.label)
    form = form.model_copy(update={'fields': [sponsor, consent]})
    store = setup(tmp_path)
    profile = save_application_profile(store, SCOPE, {'visa_sponsorship': {'US': True, 'Netherlands': False}})
    page = MagicMock(url=form.apply_url)
    monkeypatch.setattr(ats_preparation, 'inspect_application', lambda *_: {'text': 'application', 'controls': []})

    def readback(_, schema, draft, files, *, file_hashes):
        assert draft.answers[sponsor.id].source == 'profile.visa_sponsorship.Netherlands'
        no, = [o.value for o in sponsor.options if o.label == 'No']
        assert draft.answers[sponsor.id].value == no and draft.answers[consent.id].value is None
        return {'selector_handoffs': [], 'verified_values': {sponsor.id: no},
                'missing_required': [[consent.id]], 'failures': {}}

    monkeypatch.setattr(ats_preparation, 'fill_fields', readback)
    job = {'id': 'selected', 'url': form.apply_url, 'country': 'US', 'company': 'Reddit'}
    report = ats_preparation.prepare_ats_page(store, SCOPE, 'draft', {}, job, store.get(SCOPE, 'document', 'resume1'),
        profile, {}, posting, page, 1, [], {}, None, None, reader=lambda _: form)
    assert report['status'] == 'blocked' and report['missing_details'] == [consent.label]
    assert 'employer form' in report['reason'] and not report.get('answer_assessments')
