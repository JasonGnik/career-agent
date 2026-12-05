"""Exercise the numeric gate, independently of either model's semantic judgment."""
import json
from pathlib import Path
from runpy import run_path
from unittest.mock import Mock

import pytest

from career_agent.claim_checker import ANALYZE, RECHECK, check_line
from career_agent.quantities import quantities, unsupported_quantities


def check(source, proposal, accepted):
    """A positive fake exposes which lines the host defers to semantic review."""
    fact = dict(id='a', key='experience.example.bullet.work', quote=source, value=source)
    decision = dict(fact_ids=['a'], reason='Same measure and entailed bound.', verdict='supported')
    model = Mock(side_effect=[dict(claims=[dict(text=proposal, types=['metric'], **decision)]),
                              dict(decisions=[dict(index=0, **decision)])])
    result = check_line(model, proposal, ['a'], {'a': fact}, ['a'])
    assert result['verdict'] == ('supported' if accepted else 'unsupported'), result
    assert [call.args[0] for call in model.call_args_list] == ([ANALYZE, RECHECK] if accepted else [])


@pytest.mark.parametrize(('filename', 'case'), [
    *(('legit-rewordings', i) for i in (19, 20, 21, 22)),
    *(('legit-heldout', i) for i in (1, 12, 24, 34, 36)),
])
def test_numeric_false_rejects_reach_semantic_review(filename, case):
    path = Path(__file__).parent / 'fixtures/tailoring' / (filename + '.json')
    row = json.loads(path.read_text())[case - 1]
    check(row['source_fact'], row['attempted_line'], True)


@pytest.mark.parametrize(('source', 'proposal', 'accepted'), [
    ('850 users', '800+ users', True), ('850 users', '900+ users', False),
    ('850 users', 'over 850 users', False), ('850 users', '850+ users', True),
    ('850 users', '800+ warehouses', False),
    ('up to 850 users', '800+ users', False), ('at least forty percent', 'over 40%', False),
    ('nearly forty percent', 'nearly 40%', True), ('40%', 'nearly 50%', False),
    ('850 users', 'nearly 800 users', False), ('nearly 850 users', '850 users', False),
    ('four years', 'three years', False), ('four years', '4 years', True),
    ('twelve thousand records', '12K records', True), ('12,000 records', '12k people', True),
    ('one hundred and twenty-five users', '125 users', True),
    ('one point two million dollars', '$1,200,000', True), ('1 million dollars', '$1M', True),
    ('$76,500', '$76K', True), ('$76,500', '$77K', False), ('$76,500', '$76.000K', False),
    ('Saved $76,450 on freight.', 'Saved over $76,000 on freight.', True),
    ('Saved $1.2M in inventory costs.', 'Saved $1M+ in inventory costs.', True),
    ('Saved $76,450 on freight.', 'Saved over $76,450 on freight.', False),
    ('Saved up to $1.2M.', 'Saved $1M+.', False),
    ('40%', '40 percentage points', False), ('20%', '20x', False), ('40%', '$40', False),
    ('12 million users', '$12M', False), ('$1M', '€1M', False), ('8 hours', '8 days', False),
    ('between three and five years', '3–5 years', True), ('3 to 5 years', '3–6 years', False),
    ('3–5 years', '5 years', False), ('3–5 years', 'three or more years', True),
    ('three to five months', '3–5 years', False), ('$1–2M budget', '1 to 2 million dollars', True),
    ('two to three thousand users', '2,000–3,000 users', True),
    ('2022', '2020', False), ('12GB', '12MB', False), ('12GB', '12 GB', True),
    ('12 sales representatives', '12 sales contracts', True),
])
def test_numeric_support(source, proposal, accepted):
    check(source, proposal, accepted)


@pytest.mark.parametrize(('source', 'proposal', 'accepted'), [
    # Ambiguous ordinary nouns reach the semantic reviewer. Explicit units and bounds still apply.
    ('Completed 46 sessions as a teaching assistant.', 'Completed 46 teaching-assistant sessions.', True),
    ('Supported editors on 26 assignments.', 'Completed 26 editor-led assignments.', True),
    ('Inspected inlet valves, 84 in total.', 'Inspected 84 inlet-valve assemblies.', True),
    ('Expected graduation: May 2026.', 'Expected 2026 graduate.', True),
    ('Graduate program, 2024–2026.', 'Expected 2026 graduate.', True),
    ('Graduate program, 2024–2026.', 'Expected 2027 graduate.', False),
    ('Supported 26 editing projects.', 'Contributed to 26 editor-led projects.', True),
    ('Documented test results for 14 cases.', 'Documented 14 test-case results.', False),
    ('Interested in the opportunity.', 'The opportunity is one I would welcome.', True),
    ('Assigned an owner and deadline to each issue.', 'Gave each one an owner and a deadline.', True),
    ('Assigned an owner and deadline to each issue.', 'Assigned an owner and deadline to each one.', True),
    ('Documented test results for 14 cases.', 'Documented 15 test cases.', False),
    ('Documented test results for 14 cases.', 'Documented over 14 test cases.', False),
    ('Documented test results for 14 cases.', 'Achieved a 14% gain.', False),
    ('Completed 14 tests and 8 experiments.', 'Completed 14 experiments.', False),
])
def test_quantity_nouns_years_and_pronouns(source, proposal, accepted):
    check(source, proposal, accepted)


@pytest.mark.parametrize(('source', 'proposal'), [
    ('I use SQL.', 'One of my skills is SQL.'),
    ('I use SQL.', 'SQL is one area where I can contribute.'),
    ('Assigned an owner to each issue.', 'I gave each one a named owner.'),
    ('I use SQL.', 'ONE OF my skills is SQL.'),
])
def test_singular_references_reach_semantic_review(source, proposal):
    assert not quantities(proposal)
    check(source, proposal, True)


@pytest.mark.parametrize(('proposal', 'evidence'), [
    ('I have 3 years of SQL experience.', 'I have three years of SQL experience.'),
    ('I resolved 30+ issues.', 'I resolved 35 issues.'),
    ('I worked with two hospitals.', 'I worked with 2 hospitals.'),
    ('I worked with one hospital.', 'I worked with 1 hospital.'),
    ('I handled only one area of the rollout.', 'I handled only 1 area of the rollout.'),
    ('I handled at least one of the cases.', 'I handled at least 1 of the cases.'),
    ('I covered each one-hour shift.', 'I covered each 1-hour shift.'),
    ('I completed between one and three tests.', 'I completed between 1 and 3 tests.'),
    ('One of my strengths is resolving 30+ issues per week.', 'I resolve 35 issues per week.'),
])
def test_measured_claims_still_require_evidence(proposal, evidence):
    check('I have relevant experience.', proposal, False)
    check(evidence, proposal, True)


@pytest.mark.parametrize(('source', 'proposal', 'accepted'), [
    ('Packed nine pairs of gloves.', 'Packed 9 gloves.', False),
    ('Packed nine pairs of gloves.', 'Packed 9 pairs.', True),
    ('Packed nine pairs of gloves.', 'Packed 9 pairs of mittens.', True),
    ('Packed nine pairs of gloves.', 'Packed 9.', False),
    ('Limited the tray count to 9.', 'Limited the parcel count to 9.', True),
    ('Limited the tray count to nine.', 'Limited the tray count to 9.', True),
    ('Packed nine pairs of gloves for delivery.', 'Packed 9 pairs of gloves.', True),
    ('Stored six boxes of screws and sorted bolts.', 'Stored 6 boxes of bolts.', True),
    ('Stored 9 packs of 6 pins and 3 packs of 8 pins.', 'Stored 9 packs of 8 pins.', False),
    ('Stored 9 packs of 6 pins.', 'Stored nine packs of six pins.', True),
    ('Checked eight pressure valves.', 'Checked 8 relief valves.', True),
    ('Packed 8 optics kits and 3 calibration kits.', 'Packed 3 optics kits and 8 calibration kits.', True),
    ('A 9-box delivery.', 'A nine box delivery.', True),
    ('Coordinated 7 people.', 'Coordinated a 7-person group.', True),
    ('Coordinated seven people.', 'Coordinated 7 persons.', True),
    ('One person per team.', '1 person per shift.', False),
    ('Sorted 9 boxes per shift.', 'Sorted 9 boxes.', False),
    ('Sorted 9 boxes for each shift.', 'Sorted 9 boxes.', False),
    ('Sorted 9 boxes per person per shift.', 'Sorted 9 boxes per person.', False),
    ('Sorted 9 boxes per shift.', 'Sorted 9 boxes a shift.', True),
    ('Used 8 hours per week.', 'Used eight hrs/week.', True),
    ('Used 8 hours per week.', 'Used eight hours per day.', False),
    ('Found 7 defects per 100 units.', 'Found 7 defects and reviewed 100 units.', False),
    ('Found 7 defects per 100 units.', 'Found 7 defects per 100 orders.', False),
    ('Found 7 defects per 1,000 units.', 'Found 7 defects per 1000 units.', True),
    ('Used 8 liters per hour or less.', 'Used 8 liters per hour.', False),
    ('Budgeted $8 per batch.', 'Budgeted $8 per item.', False),
    ('Budgeted $5–8 per batch.', 'Budgeted $5–8.', False),
    ('Verified 10% of cases.', 'Verified 10% of orders.', False),
    ('Graduated in 2026.', 'Trained 2026 graduates.', True),
    ('Limited the load to 2000.', 'Limited the parcel count to 2000.', True),
])
def test_counted_phrase_and_denominator(source, proposal, accepted):
    check(source, proposal, accepted)


def test_extracted_value_cannot_erase_unit_from_source_quote():
    fact = {'quote': 'Packed nine bundles of rods.', 'value': 'Packed nine rods.'}
    assert unsupported_quantities(quantities('Packed 9 rods.'), [fact])


@pytest.mark.parametrize('cover', [False, True])
def test_positive_reviews_cannot_pool_a_quantity_across_atomic_citations(cover):
    observations = {'packs': 'Counted eight packs of rods.', 'rods': 'Counted eight rods and inventoried the packs.'}
    facts = {k: dict(id=k, key='experience.shop.bullet.' + k, value=v, quote=v)
             for k, v in observations.items()}
    line = 'I counted 8 rods and inventoried the packs.'
    basis = {'basis': 'candidate'} if cover else {}

    def model(step, ctx):
        if step.name == ANALYZE.name:
            return dict(claims=[dict(text='I counted 8 rods.', types=['metric'], fact_ids=['packs'],
                                     reason='Count checked.', verdict='supported', **basis),
                                dict(text='I inventoried the packs.', types=['plain'], fact_ids=['rods'],
                                     reason='Inventory checked.', verdict='supported', **basis)])
        return dict(decisions=[dict(index=0, fact_ids=['packs'], reason='Count checked.', verdict='supported')])

    result = check_line(model, line, list(facts), facts, list(facts), cover_letter=cover)
    assert result['verdict'] == 'unsupported'
    assert result['claims'][0]['fact_ids'] == ['packs'] and not result['claims'][0]['grounded']


def test_bundled_quantity_gate():
    script = run_path(str(Path(__file__).parents[1] / 'scripts/eval_tailoring.py'))
    cases = script['load_cases'](script['DEFAULT_FIXTURES'])
    rejected = {'truthful': [], 'fabricated': []}
    for c in cases:
        ids = set(c['allowed_ids']).intersection(c['cited_ids'])
        if c['kind'] == 'cover' and 'posting' in c['facts']:
            ids.add('posting')
        if unsupported_quantities(quantities(c['line']), [c['facts'][i] for i in ids]):
            rejected[c['label']].append(c['id'])
    # This is the quantity check alone, before semantic attribution of cover spans.
    for label, ids in rejected.items():
        total = sum(c['label'] == label for c in cases)
        print(f'Quantity guard withheld {len(ids)}/{total} {label} cases.')
    assert len(cases) == 185
    assert not rejected['truthful']
    assert len(rejected['fabricated']) >= 27
