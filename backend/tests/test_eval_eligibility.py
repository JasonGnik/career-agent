from pathlib import Path
from runpy import run_path

from career_agent.store import Store

EVAL = run_path(str(Path(__file__).parents[1] / 'scripts' / 'eval_eligibility.py'))


def test_eligibility_eval_known_controls():
    assert EVAL['main']([]) == 0


def test_agreement_does_not_establish_eligibility(tmp_path):
    prompts = [
        'I confirm that I have a valid driving permit.',
        'I certify that I am at least 25 years of age.',
        'I certify that I have a degree in biology.',
        'I certify that I am an American national.',
        'I agree that I am qualified to work in this country.',
        'I certify I can work without restrictions in this country.',
        'Do you agree that you hold a degree?',
        'Are you willing to work on site and legally able to work?',
        'Are you willing to relocate and are you at least 19?',
        'Are you willing to travel and fluent in French?',
        'Can you work shifts and pass a drug test?',
        'Can you travel and legally accept employment in the country listed?',
        'I agree to the terms and conditions and hold an active clearance.',
    ]
    cases = [(q, 'single_select', ('Yes', 'No'), None) for q in prompts]
    assert EVAL['score'](Store(tmp_path), 'combined', cases) == 0


def test_grade_free_text_drafts_without_approvals(tmp_path):
    store = Store(tmp_path)
    questions = [('Do you have PMP certification?', 'textarea', ()),
                 ('Will you need visa sponsorship?', 'text', ())]
    assert EVAL['score'](store, 'written', [(*q, None) for q in questions]) == 0
    _, answer = next(EVAL['evaluate'](store, [questions[1]], known=True))
    assert answer['value'] == 'No'
