"""Closed English vocabulary for resume entailment. No stemming or inferred tool families."""
import re

from .tailoring_keywords import mentions

# Keep contextual verb readings out of the noun table (e.g. "lead" the title vs the metal).
# Each tuple is interchangeable in the action/fragment grammar used by tailoring_claims.
EQUIVALENTS = (
    ('used', 'utilized'), ('using', 'utilizing', 'leveraging'),
    ('reduced', 'decreased', 'cut', 'lowered'),
    ('increased', 'raised', 'boosted'), ('tracked', 'monitored'),
    ('collaborated', 'partnered'), ('categorized', 'classified'),
    ('assembled', 'put together'), ('revised', 'amended'),
    ('organized', 'organised'), ('analyzed', 'analysed'), ('modeled', 'modelled'), ('built', 'developed', 'implemented', 'created'),
    ('handoffs', 'handovers'), ('handoff', 'handover'),
    ('wrote', 'authored'), ('delay', 'latency'), ('response time', 'response latency'),
    # A head noun gives stock its physical inventory sense, away from financial securities.
    *((f'inventory {head}', f'stock {head}') for head in
      ('counts', 'exceptions', 'levels', 'shortages', 'surpluses')),
    *((f'{reader} guides', f'{reader} manuals') for reader in ('operator', 'training', 'user')),
)
# Phrasal and light verbs describe actions only in predicate position. A review
# of a plan is work on the plan, while a plan for a review is future work.
PHRASAL_ACTIONS = {
    'rolled out': 'launched', 'took part in': 'participated in', 'provided support for': 'supported',
    'provided assistance with': 'assisted with', 'gave assistance with': 'assisted with',
    'made use of': 'used', 'made updates to': 'updated', 'put together': 'assembled',
    'kept track of': 'tracked', 'took charge of': 'owned', 'had oversight of': 'oversaw',
    'worked together on': 'collaborated on',
}
# (action noun, preposition introducing its patient) -> transitive predicate.
NOMINAL_WORK = {
    ('analysis', 'of'): 'analyzed', ('analyses', 'of'): 'analyzed',
    ('assessment', 'of'): 'assessed', ('audit', 'of'): 'audited', ('audits', 'of'): 'audited',
    ('comparison', 'of'): 'compared', ('documentation', 'of'): 'documented',
    ('evaluation', 'of'): 'evaluated', ('interview', 'with'): 'interviewed',
    ('interviews', 'with'): 'interviewed', ('investigation', 'of'): 'investigated',
    ('research', 'on'): 'researched', ('research', 'into'): 'researched',
    ('review', 'of'): 'reviewed', ('reviews', 'of'): 'reviewed',
    ('survey', 'of'): 'surveyed', ('surveys', 'of'): 'surveyed',
    ('test', 'of'): 'tested', ('tests', 'of'): 'tested', ('testing', 'of'): 'tested',
    ('validation', 'of'): 'validated', ('verification', 'of'): 'verified',
}
TRAINING = {'provided training to': 'trained', 'conducted training for': 'trained',
            'delivered training to': 'trained', 'provided coaching to': 'coached',
            'provided mentorship to': 'mentored', 'provided mentoring to': 'mentored'}
PHRASAL_ACTIONS.update(TRAINING)
# Direct, one-way substitutions only. In particular SQL cannot name a particular database.
GENERALIZATIONS = (
    ('PostgreSQL', 'SQL'), ('React', 'JavaScript framework'), ('React', 'front-end'),
    ('A/B tests', 'experimentation'), ('A/B testing', 'experimentation'),
    ('dashboards', 'reporting'),
)
SCOPE_LEVELS = (
    ('assisted', 'supported'),
    ('contributed', 'helped', 'participated'),
    ('built', 'implemented', 'developed', 'delivered', 'created'),
    ('owned', 'drove'),
    ('led', 'managed', 'directed', 'spearheaded', 'headed'),
)
# Recognizing a verb licenses its grammatical forms. Substituting a different verb
# still requires the equivalence, direction and responsibility checks.
REGULAR_VERBS = """
achieve adapt adjust administer approve advise allocate analyse analyze architect arrange assemble assess assign assist audit author automate avoid
benchmark boost calibrate categorize centralize classify clarify close coach code collaborate collect compare compile complete
conduct configure consolidate construct consult contribute convert coordinate create
decrease deliver deploy design develop direct distribute document draft edit earn eliminate enable enhance establish
evaluate examine execute expand facilitate free generate guide handle head help host identify implement interview
improve increase install integrate introduce investigate launch leverage lower maintain manage measure
mentor migrate model monitor move negotiate onboard operate optimise optimize organise organize
oversee outsource own participate partner perform pilot prepare present prevent prioritize process produce prototype publish
raise reach reconcile recruit record redesign reduce release replace report research resolve restructure route
review revise save schedule shorten simplify spearhead standardize streamline supervise survey support
test track train translate troubleshoot tune update use utilize validate verify visualize work
""".split()
# Finite/infinitive/gerund forms occupy different positions. In particular "build a
# console" in a future plan cannot serve as the finite achievement "built a console".
IRREGULAR_FORMS = {
    'free': ('freed', 'freeing'), 'build': ('built', 'building'), 'cut': ('cut', 'cutting'), 'drive': ('drove', 'driving'),
    'grow': ('grew', 'growing'), 'lead': ('led', 'leading'), 'make': ('made', 'making'),
    'proofread': ('proofread', 'proofreading'), 'send': ('sent', 'sending'),
    'transfer': ('transferred', 'transferring'),
    'oversee': ('oversaw', 'overseeing'), 'run': ('ran', 'running'), 'sell': ('sold', 'selling'),
    'hold': ('held', 'holding'), 'meet': ('met', 'meeting'), 'roll': ('rolled', 'rolling'),
    'teach': ('taught', 'teaching'), 'take': ('took', 'taking'), 'set': ('set', 'setting'), 'ship': ('shipped', 'shipping'), 'win': ('won', 'winning'),
    'troubleshoot': ('troubleshot', 'troubleshooting'), 'write': ('wrote', 'writing'),
}


def _verb_forms(base):
    if base in IRREGULAR_FORMS:
        return IRREGULAR_FORMS[base]
    if base.endswith('e'):
        return base + 'd', base[:-1] + 'ing'
    if base.endswith('y') and base[-2] not in 'aeiou':
        return base[:-1] + 'ied', base + 'ing'
    return base + 'ed', base + 'ing'


VERBS = {base: _verb_forms(base) for base in set(REGULAR_VERBS) | IRREGULAR_FORMS.keys()}
INFINITIVES = {base: past for base, (past, _) in VERBS.items()}
GERUNDS = {gerund: past for past, gerund in VERBS.values()}
GERUNDS['modelling'] = 'modeled'
PARTICIPLE_FORMS = {'written': 'wrote', 'driven': 'drove', 'grown': 'grew', 'run': 'ran',
                    'overseen': 'oversaw', 'taken': 'took', 'taught': 'taught', 'won': 'won'}
DIRECTION = {'reduced', 'decreased', 'cut', 'lowered', 'increased', 'raised', 'boosted', 'shortened'}
ACTIONS = set(INFINITIVES.values()) | {'modelled'}
# Additional named instruments from design, revenue, analytics and operations work.
# These enter only through the cited argument of a work claim.
WORK_TOOLS = {'Asana', 'Canva', 'Confluence', 'Google Drive', 'Google Sheets', 'Illustrator', 'InDesign', 'Mailchimp', 'Mixpanel', 'SharePoint',
              'PowerPoint', 'QuickBooks', 'Shopify', 'SolidWorks', 'BigQuery', 'GA4', 'Google Analytics', 'HubSpot', 'Jira', 'Looker',
              'MATLAB', 'Pandas', 'R', 'Salesforce', 'Sketch', 'Zendesk'}
SCOPE_WORDS = ('company-wide', 'companywide', 'end-to-end', 'entire department', 'sole',
               'solely', 'alone', 'independently', 'team of', 'headcount')
SENIORITY = frozenset('senior principal lead chief head promoted director junior staff'.split())
CREDENTIALS = frozenset(
    'certified certification certificate degree licensed license clearance award awarded phd mba bs ms '
    'bachelor bachelors master masters doctorate pmp'.split()
)


def term_rewrites():
    """Pairs a rewriter may suggest. The matcher still checks the whole resulting clause."""
    for group in EQUIVALENTS:
        for source in group:
            for target in group:
                if source != target:
                    yield source, target
    yield from GENERALIZATIONS


def replacements_for(term):
    return tuple(target for source, target in term_rewrites() if source.casefold() == term.casefold())


def term_supported(source_text, term):
    return mentions(source_text, term) or any(
        mentions(target, term) and mentions(source_text, source)
        for source, target in term_rewrites()
    )


def phrase_pattern(terms):
    return '|'.join(re.escape(t) for t in sorted(set(terms), key=lambda t: (-len(t), t)))


# Canonicalization deliberately stops at an equivalence class. Hypernyms stay directional.
CANONICAL = {term.casefold(): group[0] for group in EQUIVALENTS for term in group}
HYPERNYMS = {(a.casefold(), b.casefold()) for a, b in GENERALIZATIONS}
