import json
from unittest.mock import Mock

import pytest

from career_agent.monid_people import MonidError
from career_agent.recruiter_cache import cached_profile
from career_agent.recruiter_identity import current_identity
from career_agent.recruiter_ranking import profile_person, shared_evidence
from career_agent.store import Store

URL = 'https://www.linkedin.com/in/recruiter-placeholder'
DAY = '2026-12-24'


def test_profile_survives_restart_with_only_employer_and_ranking_evidence(tmp_path):
    fetch = Mock(return_value={'profile': {
        'name': 'Recruiter Fixture', 'currentTitle': 'Technical Recruiter', 'linkedinUrl': URL,
        'currentCompany': {'name': 'Studio', 'website': 'https://studio.test/about'},
        'email': 'contact@studio.test', 'headline': 'Engineering contact@studio.test',
        'experience': [
            {'company': 'Studio', 'isCurrent': True, 'companyLinkedinUrl': 'linkedin.com/company/studio'},
            {'companyName': 'Prior', 'isCurrent': False, 'description': 'discard this'},
        ],
        'education': [{'schoolName': 'Academy', 'notes': 'discard this'}],
    }})
    cached_profile(Store(tmp_path), 'local', DAY, URL, fetch)
    store = Store(tmp_path)
    profile = cached_profile(store, 'local', DAY, URL, fetch)
    assert fetch.call_count == 1
    assert current_identity(profile) == {'domain': 'studio.test', 'linkedin': 'linkedin.com/company/studio'}
    person = profile_person(profile, URL)
    assert person['company'] == 'Studio' and person['title'] == 'Technical Recruiter'
    assert shared_evidence(person, [('school', 'Academy'), ('employer', 'Prior')], 'Studio') == [
        'Shared school: Academy.', 'Shared past employer: Prior.']
    serialized = json.dumps(store.all('local', 'monid_profile'))
    assert '@' not in serialized and 'discard this' not in serialized


def test_misses_are_scoped_and_expire_but_provider_errors_do_not_stick(tmp_path):
    store = Store(tmp_path)
    fetch = Mock(side_effect=[MonidError('Retry later'), None, None, None, {'name': 'New Fixture'}])
    with pytest.raises(MonidError):
        cached_profile(store, 'local', DAY, URL, fetch)
    for _ in range(2):
        assert cached_profile(store, 'local', DAY, URL, fetch) is None
    assert fetch.call_count == 2
    assert cached_profile(store, 'other', DAY, URL, fetch) is None
    assert cached_profile(store, 'local', DAY, URL + '-2', fetch) is None
    assert cached_profile(store, 'local', '2026-12-25', URL, fetch)['name'] == 'New Fixture'
