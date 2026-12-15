import json
from types import SimpleNamespace

import pytest

from career_agent.finder.preferences import WorkAuthorization, eligibility, load_preferences
from career_agent.store import Store, ident

LOCAL = 'local-candidate'
QUESTION = 'answers.Are you a US citizen?'
US = 'united states'
JOB = SimpleNamespace(title='Engineer', location='United States', description='US citizens only.')


def fact(store, key, value, *, scope=LOCAL, source='user_edit', status='active', confidence=1):
    with store.db() as db:
        db.execute("""INSERT INTO profile_facts VALUES (?, ?, 'application', ?, ?, ?, 'fixture',
                      '', ?, ?, 'today', 'today')""",
                   (ident(), scope, 'application.' + key, json.dumps(value), source, confidence, status))


def legacy(root, citizen):
    (root / 'finder-preferences.json').write_text(json.dumps({
        'career_goals': ['Research'], 'behavioral_preferences': ['Pair work'],
        'can_meet_clearance': True,
        'work_authorization': {'US': {'citizen': citizen, 'authorized': True, 'needs_sponsorship': False},
                               'Canada': {'citizen': False}},
    }))


@pytest.mark.parametrize('answer, expected', [(' Yes ', True), ('NO', False)])
def test_current_answer_overrides_only_citizenship(tmp_path, answer, expected):
    store = Store(tmp_path)
    legacy(tmp_path, not expected)
    before = load_preferences(store, LOCAL)
    assert before.work_authorization[US].citizen is not expected
    fact(store, QUESTION, answer)
    prefs = load_preferences(store, LOCAL)
    before.work_authorization[US].citizen = expected
    assert prefs == before
    reason, unknown = eligibility(JOB, prefs)
    assert bool(reason) is (not expected) and not unknown


def test_direct_answers_without_file(tmp_path):
    store = Store(tmp_path)
    fact(store, 'answers.Are you a U.S. citizen?', 'Yes')
    fact(store, QUESTION, 'No', scope='second')
    assert load_preferences(store, LOCAL).work_authorization[US].citizen is True
    assert load_preferences(store, 'second').work_authorization[US].citizen is False


@pytest.mark.parametrize('key', [QUESTION, 'answers.Are you a United States citizen?', 'citizenship.USA'])
def test_conflicting_confirmations_are_unknown(tmp_path, key):
    store = Store(tmp_path)
    legacy(tmp_path, False)
    fact(store, QUESTION, 'No')
    fact(store, key, True if key.startswith('citizenship.') else 'Yes')
    assert eligibility(JOB, load_preferences(store, LOCAL)) == (None, True)


def test_country_specific_boolean_facts(tmp_path):
    store = Store(tmp_path)
    legacy(tmp_path, True)
    fact(store, 'citizenship.U.S.', False)
    fact(store, 'citizenship.Canada', True)
    fact(store, 'citizenship.France', False)
    countries = load_preferences(store, LOCAL).work_authorization
    assert {k: v.citizen for k, v in countries.items()} == {US: False, 'canada': True, 'france': False}


def test_indirect_and_unusable_evidence_stays_unknown(tmp_path):
    store = Store(tmp_path)
    fact(store, 'work_authorization.US', True)
    fact(store, 'can_meet_clearance.US', True)
    fact(store, 'visa_sponsorship.US', False)
    fact(store, 'location', 'United States')
    fact(store, 'answers.Are you a US citizen or permanent resident?', 'Yes')
    fact(store, QUESTION, 'Yes', status='superseded')
    fact(store, QUESTION, 'No', confidence=0.2)
    fact(store, QUESTION, 'Yes', source='resume')
    fact(store, QUESTION, 'Maybe')
    fact(store, 'citizenship.US', 'False')
    assert load_preferences(store, LOCAL).work_authorization[US] == WorkAuthorization(
        authorized=True, can_meet_clearance=True, needs_sponsorship=False)


@pytest.mark.parametrize('owner, other', [(LOCAL, 'second'), ('second', LOCAL)])
def test_private_file_only_applies_to_owner(tmp_path, owner, other):
    store = Store(tmp_path)
    if owner != LOCAL:
        store.put('', 'workspace', 'private_profile', {'scope': owner})
    legacy(tmp_path, False)
    fact(store, 'work_authorization.Canada', True, scope=other)
    assert load_preferences(store, owner).work_authorization[US].citizen is False
    prefs = load_preferences(store, other)
    assert prefs.work_authorization == {'canada': WorkAuthorization(authorized=True)}
    assert not prefs.career_goals and not prefs.behavioral_preferences and prefs.can_meet_clearance is None
    (tmp_path / 'finder-preferences.json').write_text('invalid')
    assert load_preferences(store, other) == prefs
    with pytest.raises(ValueError):
        load_preferences(store, owner)


def test_conflicting_legacy_aliases_are_unknown_until_confirmed(tmp_path):
    store = Store(tmp_path)
    (tmp_path / 'finder-preferences.json').write_text(json.dumps({'work_authorization': {
        'USA': {'citizen': True}, 'United States': {'citizen': False, 'authorized': True},
    }}))
    assert load_preferences(store, LOCAL).work_authorization[US] == WorkAuthorization(authorized=True)
    fact(store, QUESTION, 'No')
    assert load_preferences(store, LOCAL).work_authorization[US].citizen is False
