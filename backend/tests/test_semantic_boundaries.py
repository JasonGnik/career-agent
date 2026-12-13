"""Verify that Apply respects the same boundaries as canonical retrieval."""

import pytest

from career_agent.answer_memory import MemorySnapshot, resolve_question
from career_agent.ats_schema import ApplicationForm, FormField
from career_agent.deck_answers import ApplyProfile, draft_answers, remember_answer
from career_agent.store import Store


AUTH = 'Are you authorized to work in Canada?'
PERMITTED = 'Are you legally permitted to work in Canada?'
UNRESTRICTED = 'Are you legally authorized to work in Canada for any employer?'
SKILL = 'Do you have experience using PostgreSQL?'


def approval_and_draft(tmp_path, original, follow_up, *, kind='boolean', value='Yes',
                       country='Canada', section='', original_section='', scope='candidate'):
    def control(label, section):
        return FormField(id='q', name='q', label=label, type=kind, raw_type=kind,
                         section=section, required=True)

    store = Store(tmp_path)
    posting = dict(company='Luminary', description='', title='Engineer', country='Canada',
                   url='https://job-boards.greenhouse.io/luminary/jobs/1')
    with store.db() as db:
        remember_answer(db, 'candidate', control(original, original_section), posting, value,
                        finder_id=1, country='Canada', stamp='2026-11-02T10:00:00Z')
    job = dict(posting, country=country, url='https://job-boards.greenhouse.io/luminary/jobs/2')
    question = control(follow_up, section)
    resolution = resolve_question(MemorySnapshot(store, scope), question, job, country=country)
    form = ApplicationForm(ats='greenhouse', title=job['title'], board='luminary', job_id='2',
                           country=country, apply_url=job['url'], source_url='', fields=[question])
    answers, _ = draft_answers(store, scope, form, job, {}, {}, ApplyProfile())
    return resolution, answers['q']


@pytest.mark.parametrize('original,follow_up,kind,value', [
    (AUTH, PERMITTED, 'boolean', 'Yes'),
    ('Do you require visa sponsorship to work in Canada now?',
     'Do you currently need visa sponsorship in Canada?', 'boolean', 'No'),
    (SKILL, 'Have you worked with PostgreSQL before?', 'boolean', 'Yes'),
    ('What city do you live in?', 'Which city is home for you?', 'text', 'Tulsa'),
])
def test_reworded_approval_reaches_apply_with_its_evidence(tmp_path, original, follow_up, kind, value):
    resolution, draft = approval_and_draft(tmp_path, original, follow_up, kind=kind, value=value)
    assert resolution.value == draft.value == value
    assert resolution.evidence_ids
    assert draft.memory.evidence_ids == list(resolution.evidence_ids)
    assert draft.evidence[0]['question'] == original


@pytest.mark.parametrize('original,follow_up,context', [
    (AUTH, PERMITTED, {'scope': 'another-candidate'}),
    (AUTH, PERMITTED, {'country': 'France'}),
    (AUTH, PERMITTED, {'section': 'Details of your spouse'}),
    (AUTH, PERMITTED, {'section': 'Information for a parent'}),
    (AUTH, PERMITTED, {'original_section': 'Details of your spouse'}),
    (AUTH, UNRESTRICTED, {}),
    (AUTH, 'Do you have the full right to work in Canada?', {}),
    (AUTH, 'Are you authorized to work in Canada for Luminary?', {}),
    ('Are you authorized to work in Canada for Luminary?', PERMITTED, {}),
    (UNRESTRICTED, PERMITTED, {}),
    ('Will you require visa sponsorship in Canada in the future?',
     'Do you require visa sponsorship in Canada now?', {}),
    ('Do you currently hold a security clearance?', 'Are you eligible to obtain a security clearance?', {}),
    (SKILL, 'Have you ever run PostgreSQL in a production system?', {}),
])
def test_changed_assertion_stays_blank_in_apply(tmp_path, original, follow_up, context):
    resolution, draft = approval_and_draft(tmp_path, original, follow_up, **context)
    assert resolution.value is None
    assert draft.value is None


def test_legal_slots_survive_reordered_prompts():
    from career_agent.question_families import classify

    def key(label):
        field = FormField(id='q', name='q', type='boolean', raw_type='boolean', label=label, required=True)
        return classify(field, {}, country='Canada').question_key

    future = key('Will you need sponsorship in Canada in the future')
    assert future == key('Will an employer need to sponsor you to work in Canada at a later date')
    assert future != key('Do you need sponsorship in Canada at present')
    assert future != key('Will you need sponsorship in Canada within 2 years')
    assert future != key('Will you need sponsorship in Ireland in the future')
    auth = key('Are you authorized to work in Canada')
    assert auth == key('Is it legal for you to work in Canada')
    assert auth != key('Is it legal for you to work in Canada without restrictions')
    assert key('Do you hold a security clearance') != key('Are you eligible for active security clearance')
