import pytest

from career_agent.deck_letter import grounded_letter_text, polish_paragraphs
from career_agent.deck_offline import offline_services
from career_agent.deck_writing import write_materials
from career_agent.writing import check_numbers


@pytest.mark.parametrize('claim', ['more than 100','over 25','500 or more','2,000','2000','25+'])
def test_count_tracing_accepts_matching_magnitudes(claim):
    facts = [{'quote':'Directed 100+ testers and 25+ vendors. Supported 500+ staff across 2,000+ records.'}]
    check_numbers(claim, facts, normalize_counts=True)
    with pytest.raises(ValueError):
        check_numbers('501 employees',facts,normalize_counts=True)
    with pytest.raises(ValueError):
        check_numbers('25% of vendors',facts,normalize_counts=True)


def test_removes_uncited_setting_client_and_industry_but_keeps_grounded_clause():
    facts = ['Mapped records with 25+ vendors for Mosaic Labs.']
    text = 'At a pharmaceutical-adjacent records project, I mapped records with more than 25 vendors.'
    assert grounded_letter_text(text,facts,'','evidence') == 'I mapped records with more than 25 vendors.'
    for claim in ('I mapped records in banking.', 'I mapped records for Quartz Partners.'):
        assert grounded_letter_text(claim,facts,'','evidence') == ''
    assert grounded_letter_text('I mapped records for Mosaic Labs.',facts,'','evidence')


def test_articles_openers_and_duplicate_sentences():
    texts = ['As a project manager at Mosaic Labs, I led a inventory review.',
             'As a project manager at Mosaic Labs, my team built a Epic report.',
             'My team built an Epic report.', 'I worked with an university and a hourly reviewer.']
    assert polish_paragraphs([texts],['evidence'],'') == [[
        'As a project manager at Mosaic Labs, I led an inventory review.',
        'My team built an Epic report.', 'I worked with a university and an hourly reviewer.']]


def test_signed_letter_caps_words_and_retains_quantified_evidence():
    _, fake, _ = offline_services()
    calls = []
    def call(step,context):
        calls.append(step.name)
        result = fake(step,context)
        if step.name == 'draft_apply_card':
            evidence = result['paragraphs'][1]['sentences']
            evidence.append(dict(text='I mapped more than 25 vendors.',fact_ids=['sample-tool']))
            evidence.append(dict(text='I mapped ' + 'many example records ' * 65 + 'across teams.',
                                 fact_ids=['sample-tool']))
        return result
    letter, _, _, _ = write_materials(call,dict(company='Example Studio',title='Engineer',description='Develop software.'),
               [dict(id='sample-tool',quote='Mapped 25+ vendors and built a sample reporting tool.')],[],'Example')
    assert 'more than 25 vendors' in letter and 'many example records' not in letter
    assert len(letter.split()) <= 280 and letter.endswith('Example')
    assert calls == ['draft_apply_card','check_apply_card']
