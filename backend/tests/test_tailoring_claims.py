"""Offline claim parsing, relation binding, and conservative entailment boundaries."""
from decimal import Decimal

import pytest

from career_agent.tailoring_claims import Measure, extract_claims
from career_agent.tailoring_grounding import ground_qualification
from career_agent.tailoring_vocabulary import term_supported


def fact(value, key='experience.lab.bullet.1', **kwargs):
    return dict(id=key, key=key, scope='candidate', value=value, confidence=1, status='active') | kwargs


def claims(text):
    return [c for clause in extract_claims(text) for arg in clause.arguments for c in arg.claims]


@pytest.mark.parametrize('text,kind,literal', [
    ('Built a console using C++.', 'tool', 'C++'),
    ('Built a console at River Meter Works.', 'named_mention', 'River Meter Works'),
    ('Worked as Principal Data Engineer.', 'title', 'Principal Data Engineer'),
    ('Earned a PMP certification.', 'credential', 'PMP'),
    ('I have a Secret clearance.', 'credential', 'clearance'),
    ('Developed a company-wide system.', 'scope', 'company-wide'),
    ('Did not use PostgreSQL.', 'polarity', 'not'),
    ('Supported operations for four years.', 'duration', 'four years'),
    ('Supported operations from June 2021.', 'date', 'June 2021'),
    ('Documented console exceptions.', 'content', 'exceptions'),
])
def test_extractor_types_claims_including_unrecognized_grammar(text, kind, literal):
    assert any(c.kind == kind and c.text == literal for c in claims(text))


def test_extractor_keeps_typed_metric_with_its_predicate_and_patient():
    reduced, raised = extract_claims('Cut report latency by 43% and increased throughput by 2x.')
    assert reduced.predicate.kind == raised.predicate.kind == 'direction'
    assert [c.text for c in reduced.arguments[0].claims] == ['report', 'latency']
    assert reduced.arguments[1].relation == 'by'
    assert reduced.arguments[1].claims[0].measure == Measure(Decimal(43), '%', '')
    assert [c.key for c in raised.arguments[0].claims] == ['throughput']
    assert raised.arguments[1].claims[0].measure == Measure(Decimal(2), 'x', '')
    assert extract_claims('Contributed to shipping.')[0].predicate.kind == 'scope'


@pytest.mark.parametrize('source,proposal,expected', [
    ('Reached 12,000 users.', 'Reached 12k users.', True),
    ('Saved $1.2M in inventory costs.', 'Saved $1M+ in inventory costs.', True),
    ('Managed a $1.2M budget.', 'Managed a $1M+ budget.', True),
    ('Managed a budget of $1.2M.', 'Managed a budget of $1M+.', True),
    ('Supported 43 users.', 'Supported over 40 users.', True),
    ('Managed a budget of up to $1.2M.', 'Managed a budget of $1M+.', False),
    ('Supported 43 employees.', 'Supported over 40 users.', False),
    ('Built software for 43 users.', 'Created software for over 40 users.', True),
    ('Increased throughput by 43.8%.', 'Raised throughput by 43.5%.', False),
])
def test_numeric_scale_and_precision(source, proposal, expected):
    result = ground_qualification(proposal, [fact(source)])
    assert result['grounded'] is expected, result


@pytest.mark.parametrize('source,proposal', [
    ('Documented stock options.', 'Documented inventory options.'),
    ('Reduced errors by up to 40%.', 'Cut errors.'),
    ('Reduced errors by 0%.', 'Cut errors.'),
    ('Reached no more than 43 users.', 'Reached no more than 40 users.'),
    ('Cut latency by <43%.', 'Cut latency by <40%.'),
    ('Reached 2 m.', 'Reached 2 million.'),
    ('Documented Project A.', 'Documented Project.'),
    ('Documented The Who.', 'Documented Who.'),
    ('Used files to react quickly.', 'Used files to front-end quickly.'),
    ('Reduced weekly cost by 43%.', 'Cut cost by 40%.'),
    ('Reduced latency to 40 hours.', 'Cut latency to 20 hours.'),
    ('Reduced latency from 43% to 20%.', 'Reduced latency from 40% to 20%.'),
    ('Reduced latency by -43%.', 'Cut latency by -40%.'),
    ('Saved less than $2M.', 'Saved $1M+.'),
    ('Reached 400 users.', 'Reached over 400 users.'),
    ('Reached 12 users.', 'Reached 12 people.'),
    ('Documented an apple.', 'Documented Apple.'),
    ('Documented changes for us.', 'Documented changes for US.'),
    ('Documented go instructions.', 'Documented Go instructions.'),
    ('Built a prototype of the API.', 'Built the API.'),
    ('Built synthetic devices.', 'Created devices.'),
    ('Reduced latency in simulations.', 'Cut latency.'),
    ('Reduced latency for six test teams.', 'Cut latency.'),
    ('A console was built by contractors.', 'Built a console.'),
    ('A console was built by contractors.', 'A console was built by me.'),
    ('I heard the group built a console.', 'I built a console.'),
    ('The team built a console.', 'Built a console.'),
    ('Documented teams that built consoles and reduced latency.', 'Reduced latency.'),
    ('Documented how Pat analyzed reports and created presentations.', 'Created presentations.'),
    ('Reduced service latency. In a simulation only.', 'Reduced service latency.'),
    ('Plan for next quarter:\nBuild reporting for customers.', 'Build reporting for customers.'),
    ('Planning to build a console.', 'Built a console.'),
    ('Built a prototype.', 'Delivered a prototype.'),
    ('Led a team.', 'Managed a team.'),
    ('Build a console.', 'Built a console.'),
    ('Managed a release.', 'Developed a release.'),
    ('Worked for eight years.', 'Worked for seven years.'),
    ('Built a console in May 2022.', 'Developed a console in May 2023.'),
    ('Used SQL.', 'Used SQL. Led support.'),
    ('Used SQL.', 'Used SQL.\nOwned reporting.'),
])
def test_assertions_cannot_change_actor_metric_head_scope_or_qualifiers(source, proposal):
    result = ground_qualification(proposal, [fact(source)])
    assert not result['grounded'] and result['flags']
    assert any(not claim['grounded'] and claim['reason'] for claim in result['claims'])


def test_unparseably_long_number_stays_literal():
    n = '9' * 900
    result = ground_qualification(f'Saved {n} users.', [fact(f'Saved {n[:-1]}8 users.')])
    assert not result['grounded'] and n in str(result['flags'])


def test_role_slots_never_supply_work_content_or_dates_of_an_achievement():
    bullet = fact('Built dashboards.')
    org = fact('SQL', key='experience.lab.company')
    title = fact('Data Analyst', key='experience.lab.title')
    start = fact('2020', key='experience.lab.start')
    end = fact('2024', key='experience.lab.end')
    unrelated = fact('New Forge', key='experience.other.company')
    foreign = fact('Other Co', key='experience.lab.company', scope='another-person')
    roles = [org, title, start, end, unrelated, foreign]
    ok = ground_qualification('As Data Analyst at SQL, created dashboards.', [bullet], role_facts=roles)
    assert ok['grounded'] and set(ok['fact_ids']) == {bullet['id'], title['id'], org['id']}
    assert any(c['text'] == 'SQL' and c['kind'] == 'employer' for c in ok['claims'])
    for falsehood in ('Built dashboards in 2020.', 'Built dashboards using SQL.',
                      'At New Forge, built dashboards.', 'At Other Co, built dashboards.'):
        assert not ground_qualification(falsehood, [bullet], role_facts=roles)['grounded']


def test_merged_citations_do_not_pool_observations_or_cross_bullet_clauses():
    first, other = fact('Built a console.'), fact('Wrote SQL reports.', key='experience.lab.bullet.2')
    for proposal in ('Built a SQL console.', 'Built a console and wrote SQL reports.'):
        result = ground_qualification(proposal, [first, other])
        assert not result['grounded'] and result['flags']


def test_specific_to_general_evidence_is_directional():
    assert term_supported('Tuned PostgreSQL queries.', 'sql')
    assert not term_supported('Tuned SQL queries.', 'postgresql')
    assert not term_supported('Did not use PostgreSQL.', 'sql')


def test_existing_employer_cannot_be_replaced_by_role_metadata():
    result = ground_qualification('Cut delays by 40% at Supplier.', [fact('Reduced delays by 40% at Acme.')],
                                  role_facts=[fact('Supplier', key='experience.lab.company')])
    assert not result['grounded'] and 'Acme' in str(result['flags'])


def test_metric_review_claim_preserves_object_and_amount_after_stylistic_lead():
    source = fact('Reduced report latency by 43% using SQL.')
    text = 'Additionally, I cut report latency by over 40% using SQL.'
    result = ground_qualification(text, [source])
    metric, = [claim for claim in result['claims'] if claim['kind'] == 'metric']
    assert result['grounded'] and metric['fact_ids'] == [source['id']]
    assert 'report latency' in metric['reason'] and metric['text'] == 'over 40%'
    assert not ground_qualification('Additionally, I led report latency reductions.', [source])['grounded']


def test_context_bounds_polysemous_business_noun():
    assert term_supported('Documented inventory exceptions.', 'stock')
    assert not term_supported('Documented stock options.', 'inventory')


def test_rejected_rewrite_flag_names_the_claim_and_says_the_base_line_is_shown(tmp_path):
    from career_agent.profile_facts import import_document
    from career_agent.store import Store
    from career_agent.tailoring import tailor_resume

    store = Store(tmp_path)
    history = (b'Experience\nAnalyst at Example Mill\n2019 - Present\n'
               b'- Reduced calibration time by 20% using Python.')
    role = import_document(store, 'flag-copy', history, 'role.txt', 'resume')
    source = 'Reduced calibration time by 20% using Python.'

    def model(context):
        index = next(i for i, r in enumerate(context['base_lines']) if r['text'] == source)
        return {'edits': [{'old_index': index, 'after': 'Reduced calibration time by 20%, using Python at Epic.'}]}

    result = tailor_resume(store, 'flag-copy', {'requirements': ['Python']}, resume_id=role['id'], propose=model)
    row = next(r for r in result['diff'] if r['before'] == source)
    assert row['after'] == source
    assert row['flags'][0].startswith('Kept the original wording. The suggested rewrite was not used: ')
    assert "'Epic'" in row['flags'][0]
    assert not any(flag.startswith("','") or "''" in flag for flag in row['flags'])
