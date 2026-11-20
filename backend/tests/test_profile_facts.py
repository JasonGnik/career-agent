"""Exercise the SQLite migration and evidence history through normal application entry points."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import pytest

from career_agent.applications import get_application_profile, prepare_application, save_application_profile
from career_agent.profile_facts import candidate_profile, edit_fact, import_document, record_answer, truthfulness_lookup
from career_agent.store import Store, now

FILES = Path(__file__).parent / 'fixtures' / 'profile'
SCOPE = 'fixture-candidate'
ROLE = 'experience.example-signal-lab~signal-designer'


def upload(store, name='resume.pdf', kind='resume'):
    return import_document(store, SCOPE, (FILES / name).read_bytes(), name, kind)['id']


def test_shared_roles_conflicting_dates_and_correction_survive_restart(tmp_path):
    store = Store(tmp_path)
    resume = upload(store)
    linkedin = upload(store, 'linkedin.pdf', 'linkedin')
    assert {f['key'] for f in truthfulness_lookup(store, SCOPE, 'Avery Example')} == {
        'identity.first_name', 'identity.last_name'}
    assert {f['key'] for f in truthfulness_lookup(store, SCOPE, 'application.current_company')} == {
        ROLE + '.end', ROLE + '.company'}
    rows = truthfulness_lookup(store, SCOPE, ROLE + '.start')
    assert {r['source_ref'] for r in rows} == {resume, linkedin}
    changed = b'Experience\nSignal Designer at Example Signal Lab\nFebruary 2022 - Present'
    import_document(store, SCOPE, changed, 'revision.txt', 'resume')
    view = candidate_profile(store, SCOPE)
    roles = view['values']['experience']
    assert len([key for key in roles if key == ROLE.split('.')[1]]) == 1
    assert 'start' not in roles[ROLE.split('.')[1]]
    ids = view['conflicts'][ROLE + '.start']
    assert len(ids) == 3
    assert truthfulness_lookup(store, SCOPE, ROLE + '.start') is None
    assert truthfulness_lookup(store, 'other-candidate', 'Avery') is None
    correction = edit_fact(store, SCOPE, ids[0], 'March 2022')
    assert correction['source_kind'] == 'user_edit' and correction['source_ref'] == ids[0]
    assert truthfulness_lookup(Store(tmp_path), SCOPE, 'March 2022') == [correction]
    view = candidate_profile(store, SCOPE)
    assert ROLE + '.start' not in view['conflicts']
    assert all(row['status'] == 'superseded' for row in view['facts'] if row['id'] in ids)
    with pytest.raises(ValueError, match='changed'):
        edit_fact(store, SCOPE, ids[1], 'April 2022')
    with pytest.raises(KeyError):
        edit_fact(store, 'other-candidate', correction['id'], 'April 2022')


def test_legacy_record_and_import_keep_saved_contact_and_mark_conflicts(tmp_path):
    store = Store(tmp_path)
    legacy = {'email': 'saved@example.test', 'current_company': 'Example Previous Studio',
              'work_authorization': {'US': False}, 'judgment_policy': {'draft_motivation': True}}
    # Records populated by PR2 predate the profile facts table.
    with store.db() as db:
        db.execute('INSERT INTO records VALUES (?,?,?,?,?)',
                   (SCOPE, 'application_profile', 'current', json.dumps(legacy), now()))
    store = Store(tmp_path)
    upload(store)
    view = candidate_profile(store, SCOPE)
    assert view['application_profile']['email'] == legacy['email']
    assert view['application_profile']['current_company'] == legacy['current_company']
    assert view['application_profile']['current_title'] == ''
    assert len(view['conflicts']['application.current_company']) >= 3
    assert len(view['conflicts']['identity.email']) == 2
    saved = truthfulness_lookup(store, SCOPE, 'identity.email')[0]
    assert saved['source_ref'] == 'application_profile/current'
    edited = edit_fact(store, SCOPE, saved['id'], 'revised@example.test')
    assert edited['quote'] == 'revised@example.test'
    store.put(SCOPE, 'application_profile', 'current', {**legacy, 'answers': {'Notice?': 'Two weeks'}})
    assert get_application_profile(store, SCOPE)['email'] == 'revised@example.test'
    assert truthfulness_lookup(store, SCOPE, 'application.answers.Notice?')
    assert store.get(SCOPE, 'application_profile', 'current')['judgment_policy'] == legacy['judgment_policy']


def test_retry_import_and_interview_preserve_document_and_quote(tmp_path):
    store = Store(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: upload(store), range(2)))
    assert len(set(ids)) == len(store.all(SCOPE, 'document')) == 1
    upload(store, 'linkedin.pdf', 'linkedin')
    assert len(store.all(SCOPE, 'document')) == 1
    assert len(store.all(SCOPE, 'profile_document')) == 1
    raw = store.get(SCOPE, 'document', ids[0])
    assert raw['untrusted'] and raw['original_file']['size'] == (FILES / 'resume.pdf').stat().st_size
    key = 'criteria.salary_floor'
    weak = record_answer(store, SCOPE, key, 'it depends')
    assert weak['value'] is None and weak['confidence'] == 0
    answer = '  $140k  '
    strong = record_answer(store, SCOPE, key, answer)
    assert strong['source_ref'] == key and strong['quote'] == answer
    assert strong == record_answer(store, SCOPE, key, answer)
    assert truthfulness_lookup(store, SCOPE, key) == [strong]
    assert truthfulness_lookup(store, SCOPE, 'Avery increased profits tenfold') is None
    rows = candidate_profile(store, SCOPE)['facts']
    assert next(row['status'] for row in rows if row['id'] == weak['id']) == 'superseded'
    for row in rows:
        assert row['scope'] == SCOPE and row['source_ref'] and row['quote']
        assert row['created_at'] <= row['updated_at']


def test_application_freezes_projection_and_user_edits_retain_previous_sources(tmp_path):
    store = Store(tmp_path)
    upload(store)
    work_date = record_answer(store, SCOPE, 'criteria.start_date', '2027-01-02')
    store.put(SCOPE, 'job', 'fixture', {'title': 'Analyst', 'company': 'Sample', 'url': 'https://example.test/jobs/1'})
    packet = prepare_application(store, SCOPE, 'fixture')
    assert packet['profile']['start_date'] == '2027-01-02'
    # PUT preserves the source of unchanged fields echoed from the application form.
    save_application_profile(store, SCOPE, packet['profile'])
    assert truthfulness_lookup(store, SCOPE, 'criteria.start_date') == [work_date]
    rejected = edit_fact(store, SCOPE, work_date['id'])
    assert rejected['status'] == 'declined' and rejected['value'] is None
    assert get_application_profile(store, SCOPE)['start_date'] == ''
    assert store.get(SCOPE, 'application_revision', packet['id'] + ':1')['profile']['start_date'] == '2027-01-02'
    assert store.all(SCOPE, 'application_approval') == [] and store.all(SCOPE, 'submission_attempt') == []


def test_location_edit_updates_only_components_from_that_observation(tmp_path):
    store = Store(tmp_path)
    upload(store)
    upload(store, 'linkedin.pdf', 'linkedin')
    location = truthfulness_lookup(store, SCOPE, 'identity.location')[0]
    new = 'Boston, Massachusetts, United States'
    edited = edit_fact(store, SCOPE, location['id'], new)
    projected = get_application_profile(store, SCOPE)
    assert [projected[key] for key in ('city', 'state', 'country')] == new.split(', ')
    assert truthfulness_lookup(store, SCOPE, 'identity.city')[0]['quote'] == new
    edit_fact(store, SCOPE, edited['id'])
    assert all(not get_application_profile(store, SCOPE)[key] for key in ('location', 'city', 'state', 'country'))


def test_conflicting_country_aliases_require_explicit_resolution(tmp_path):
    store = Store(tmp_path)
    save_application_profile(store, SCOPE, {'work_authorization': {'US': True, 'United States': False}})
    view = candidate_profile(store, SCOPE)
    assert len(view['conflicts']) == 2 and view['application_profile']['work_authorization'] == {}
    key = 'application.work_authorization.US'
    edit_fact(store, SCOPE, view['conflicts'][key][0], 'No')
    assert get_application_profile(store, SCOPE)['work_authorization'] == {'US': False}
    assert not candidate_profile(store, SCOPE)['conflicts']


def test_old_contact_extraction_is_migrated_with_original_document_quote(tmp_path):
    store = Store(tmp_path)
    store.put(SCOPE, 'document', 'original', {'text': 'Sample Example\nEmail:\tsource@example.test\nResume header.'})
    store.put(SCOPE, 'profile_extraction', 'original', {'fields': ['email', 'first_name'], 'source_id': 'original'})
    with store.db() as db:
        db.execute('INSERT INTO records VALUES (?,?,?,?,?)', (SCOPE, 'application_profile', 'current',
                   json.dumps({'email': 'source@example.test', 'first_name': 'Corrected'}), now()))
    store = Store(tmp_path)
    email, = truthfulness_lookup(store, SCOPE, 'identity.email')
    assert email['source_kind'] == 'resume' and email['source_ref'] == 'original'
    assert email['quote'] == 'Email:\tsource@example.test'
    assert truthfulness_lookup(store, SCOPE, 'identity.first_name')[0]['source_kind'] == 'user_edit'


def test_unsupported_quote_rolls_back_without_publishing_an_attachment(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr('career_agent.profile_import.parse_document',
                        lambda *args: ('Untrusted input', [{'quote': 'Absent quote'}]))
    with pytest.raises(ValueError, match='quote'):
        import_document(store, SCOPE, b'Untrusted input', 'example.txt', 'resume')
    assert store.all(SCOPE, 'document') == candidate_profile(store, SCOPE)['facts'] == []
    assert not (tmp_path / 'uploads').exists()


def test_recent_employer_comparison_preserves_current_company_and_source_dates(tmp_path):
    from career_agent.profile_projection import application_evidence

    store = Store(tmp_path)
    history = b"""Experience
Designer at Earlier Fixture Studio
January 2019 - 2021
Analyst at Later Fixture Studio
May 2022 - Sept. 2024
"""
    import_document(store, SCOPE, history, 'roles.txt', 'resume')
    facts = candidate_profile(store, SCOPE)['facts']
    evidence = application_evidence(facts)['recent_company']
    assert evidence[0]['value'] == 'Later Fixture Studio'
    assert {f['value'] for f in evidence[1:]} == {'2021', 'Sept. 2024'}
    assert all(f['source_kind'] == 'resume' and f['quote'] for f in evidence)

    profile = get_application_profile(store, SCOPE)
    assert profile['recent_company'] == 'Later Fixture Studio' and profile['current_company'] == ''
    save_application_profile(store, SCOPE, profile)
    assert not any(f['key'] == 'application.recent_company' for f in candidate_profile(store, SCOPE)['facts'])
    # An explicit answer of no current employer still permits an answer about a former employer.
    record_answer(store, SCOPE, 'application.current_company', 'None')
    assert get_application_profile(store, SCOPE)['recent_company'] == 'Later Fixture Studio'

    date_fact = next(f for f in evidence if f['value'] == '2021')
    edit_fact(store, SCOPE, date_fact['id'], '10/2024')
    assert get_application_profile(store, SCOPE)['recent_company'] == 'Earlier Fixture Studio'


@pytest.mark.parametrize(('end_a', 'end_b', 'expected'), [
    ('2023', '2024', 'B'), ('2024-01', '2024-01-31', ''), ('2024-02-01', '2024-01', 'A'),
    ('unlisted', '2024', ''), (None, '2024', ''), ('2024', 'December 2024', ''),
    ('2024-04', '04/2024', ''), ('Present', 'Present', ''), ('2024', 'Present', 'B'),
])
def test_employer_order_requires_a_unique_latest_role(end_a, end_b, expected):
    from career_agent.profile_projection import project_application

    facts = []
    for company, end in [('A', end_a), ('B', end_b)]:
        for field, value in [('company', company), ('end', end)]:
            if value is not None:
                facts.append(dict(key=f'experience.{company}.{field}', value=value, status='active', confidence=1))
    assert project_application(facts)['recent_company'] == expected


def test_recent_employer_respects_disputed_dates_and_candidate_removal(tmp_path):
    store = Store(tmp_path)
    upload(store)
    profile = get_application_profile(store, SCOPE)
    assert profile['recent_company'] == profile['current_company'] == 'Example Signal Lab'
    import_document(store, SCOPE, b'Experience\nSignal Designer at Example Signal Lab\nJanuary 2022 - 2024',
                    'prior.txt', 'resume')
    assert get_application_profile(store, SCOPE)['recent_company'] == ''
    record_answer(store, SCOPE, 'application.current_company', 'Explicit Fixture Firm')
    assert get_application_profile(store, SCOPE)['recent_company'] == 'Explicit Fixture Firm'
    fact, = truthfulness_lookup(store, SCOPE, 'application.current_company')
    edit_fact(store, SCOPE, fact['id'])
    assert get_application_profile(store, SCOPE)['recent_company'] == ''
