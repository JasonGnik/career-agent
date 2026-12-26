import json

import pytest

from career_agent.apply_deck import decide, execute_deck
from career_agent.ats_drafting import Answer
from career_agent.ats_schema import FormField
from test_deck_sensitive_review import SCOPE, prepare, review, store


def test_reviewed_disclosure_is_only_approved_in_the_run_draft(store):
    (store.app_path.parent / "apply-profile.json").write_text('{"first_name":"Pat","last_name":"Example"}')
    fields = [FormField(id=name, name=name, label=label, type='text', raw_type='text',
                        section='Self-identification of disability', survey=True, required=False)
              for name, label in [('eeo[disabilitySignature]', 'Name'), ('eeo[disabilitySignatureDate]', 'Date'),
                                  ('eeo[other]', 'Name')]]
    card = prepare(store, 'https://jobs.lever.co/demo/id', *fields)
    values = review(card)
    assert all(values['reviewed_answers'][f.id] for f in fields)
    accepted = decide(store, SCOPE, 1, action='accept', **values)
    assert all(accepted['answers'][f.id]['source'] == 'review draft' for f in fields)
    captured = {}

    def filler(form, draft, *args, **kwargs):
        captured.update(draft.answers)
        return dict(status='dry_run_filled', submit_clicked=False)

    execute_deck(store, store.claim(), filler=filler)
    assert [captured[f.id].source for f in fields] == ['job_answer', 'job_answer', 'review draft']
    assert not store.all(SCOPE, 'apply_answer')


@pytest.mark.parametrize('saved,expected', [('Decline to answer', None), ('They/them', ['They/them'])])
def test_pronouns_do_not_populate_the_unselected_custom_field(store, saved, expected):
    (store.app_path.parent / 'apply-profile.json').write_text(json.dumps({'eeo': {'pronouns': saved}}))
    choices = FormField(id='pronouns', name='pronouns', label='Pronouns', type='multi_select',
                        raw_type='checkbox', required=False, survey=True,
                        options=[dict(label='They/them', value='They/them')])
    custom = FormField(id='customPronounsTextField', name='pronouns', label='Pronouns', type='text',
                       raw_type='text', required=False, survey=True)
    prior = {custom.id: Answer(value=saved, source='profile.interview')} if expected else {}
    card = prepare(store, 'https://jobs.lever.co/demo/id', choices, custom, answers=prior)
    assert card['answers'][choices.id]['value'] == expected
    assert card['answers'][custom.id]['value'] is None
