"""Exercise the numeric gate, independently of either model's semantic judgment."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from career_agent.claim_checker import ANALYZE, RECHECK, check_line


def check(source, proposal, accepted):
    fact = dict(id='a', key='experience.example.bullet.work', quote=source, value=source)
    decision = dict(fact_ids=['a'], analysis='Same measure and entailed bound. CONCLUSION: supported', verdict='supported')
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
    ('up to 850 users', '800+ users', False), ('at least forty percent', 'over 40%', False),
    ('nearly forty percent', 'nearly 40%', True), ('40%', 'nearly 50%', False),
    ('850 users', 'nearly 800 users', False), ('nearly 850 users', '850 users', False),
    ('four years', 'three years', False), ('four years', '4 years', True),
    ('twelve thousand records', '12K records', True), ('12,000 records', '12k people', False),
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
    ('12 sales representatives', '12 sales contracts', False),
])
def test_numeric_support(source, proposal, accepted):
    check(source, proposal, accepted)


@pytest.mark.parametrize(('source', 'proposal', 'accepted'), [
    ('Completed 46 sessions as a teaching assistant.', 'Completed 46 teaching-assistant sessions.', True),
    ('Supported editors on 26 assignments.', 'Completed 26 editor-led assignments.', True),
    ('Inspected inlet valves, 84 in total.', 'Inspected 84 inlet-valve assemblies.', True),
    ('Expected graduation: May 2026.', 'Expected 2026 graduate.', True),
    ('Graduate program, 2024–2026.', 'Expected 2026 graduate.', True),
    ('Graduate program, 2024–2026.', 'Expected 2027 graduate.', False),
    ('Supported 26 editing projects.', 'Contributed to 26 editor-led projects.', True),
    ('Documented test results for 14 cases.', 'Documented 14 test-case results.', True),
    ('Interested in the opportunity.', 'The opportunity is one I would welcome.', True),
    ('Documented test results for 14 cases.', 'Documented 15 test cases.', False),
    ('Documented test results for 14 cases.', 'Documented over 14 test cases.', False),
    ('Documented test results for 14 cases.', 'Achieved a 14% gain.', False),
    ('Completed 14 tests and 8 experiments.', 'Completed 14 experiments.', False),
])
def test_quantity_nouns_years_and_pronouns(source, proposal, accepted):
    check(source, proposal, accepted)
