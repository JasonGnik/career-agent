"""Extract relevance signals from posting text without interpreting it as instructions."""

import re
from functools import lru_cache

from .profile_import import INSTRUCTION

# Keep familiar multiword requirements together. Other domain terms can enter as tokens.
PHRASES = (
    'accessibility testing', 'continuous integration', 'cross-functional collaboration',
    'customer research', 'data analysis', 'data modeling', 'data visualization',
    'design systems', 'distributed systems', 'incident response', 'machine learning',
    'process improvement', 'product design', 'product management', 'project management',
    'quality assurance', 'release management', 'stakeholder management', 'user research',
    'usability testing', 'version control', 'visual design', 'interaction design',
)
TOOLS = (
    'C++', 'C#', '.NET', 'JavaScript', 'TypeScript', 'Java', 'Python', 'SQL', 'Kubernetes',
    'Figma', 'Tableau', 'Go', 'Rust', 'Docker', 'PostgreSQL', 'Excel', 'Terraform',
    'AWS', 'Git', 'Power BI', 'CI/CD', 'Snowflake', 'Airflow', 'React',
)
# Whole-entry synonyms only. Qualifiers on either side make it a different entry.
SKILL_NAMES = {'postgres': 'postgresql', 'js': 'javascript', 'ms excel': 'microsoft excel',
               'excel': 'microsoft excel', 'amazon web services': 'aws'}


def same_skill(original, proposed):
    left, right = (' '.join(s.casefold().split()) for s in (original, proposed))
    return SKILL_NAMES.get(left, left) == SKILL_NAMES.get(right, right)


STOP = set("""
a about across add all an and any apply are as at be benefits building build by can candidate
candidates collaborate company contributing demonstrate demonstrated do duties employer essential
equal equivalent excellent experience experienced expertise familiar familiarity for from full
has have help hiring how ideal in include includes including industry into is it job join
knowledge looking may minimum more must need needs neither never no none nor not of on opportunity or our past position
preferred previous prior proven qualified qualifications related relevant require required
requirement requirements requires responsibilities responsible role seeking should skill skilled
skills solid some strong successful support team teams that the their them these this through
time to tools using we well what who will with within without work worked working would year years you your
""".split())
TERM = re.compile(r'(?<!\w)(?:\.net\b|[a-z][a-z0-9]*(?:[+#]+|(?:[./-][a-z0-9]+)*))(?!\w)', re.I)
REQUIRED = re.compile(r'\b(?:required|requirements?|qualifications?|must have|must-have|essential)\b', re.I)
BOILERPLATE = re.compile(
    r'\b(?:equal opportunity|without regard to|reasonable accommodat|employee benefits|'
    r'compensation and benefits|health insurance|paid time off)', re.I)


@lru_cache(maxsize=256)
def _pattern(term):
    # C, C++ and C# are distinct. Periods inside tool names are also significant.
    return re.compile(r'(?<![\w+#])' + re.escape(term) + r'(?![\w+#])', re.I)


def _affirmative(text, match):
    """A negative requirement or a disclaimed skill cannot count as a coverage gain."""
    before = text[max(0, match.start() - 160):match.start()]
    clause = re.split(r'[.;!?()\n]|\b(?:but|however)\b', before, flags=re.I)[-1]
    if re.search(r"\b(?:no|none|neither|nor|not(?! only)|never|without|lack(?:s|ed|ing)?)\b|n['’]t\b", clause, re.I):
        return False
    after = text[match.end():match.end() + 80]
    return not re.match(r'\s+(?:experience\s+)?(?:(?:is|was|are|were)\s+)?(?:not\s+(?:required|needed|used)|unnecessary)\b',
                        after, re.I)


def mentions(text, term):
    return any(_affirmative(text, match) for match in _pattern(term).finditer(text))


def keyword_hits(text, keywords):
    return [term for term in keywords if mentions(text, term)]


def extract_keywords(job, *, named_terms=None):
    """Weight explicit requirements above the title and descriptive prose. Repeats never add weight."""
    weights = {}

    def collect(line, weight):
        if BOILERPLATE.search(line) or INSTRUCTION.search(line):
            return
        if named_terms is not None:
            for term in keyword_hits(line, named_terms):
                weights[term] = max(weight, weights.get(term, 0))
            return
        remaining = line.casefold()
        for term in (*PHRASES, 'power bi'):
            pattern = r'(?<!\w)' + re.escape(term) + r'(?!\w)'
            if re.search(pattern, remaining):
                if mentions(remaining, term):
                    weights[term] = max(weight, weights.get(term, 0))
                remaining = re.sub(pattern, ' ', remaining)
        for match in TERM.finditer(remaining):
            term = match[0]
            if (term not in STOP and (len(term) > 1 or term in {'r', 'c'})
                    and _affirmative(remaining, match)):
                weights[term] = max(weight, weights.get(term, 0))

    for field, weight in [('title', 2), ('description', 1), ('requirements', 4)]:
        value = job.get(field) or ''
        values = value if isinstance(value, (list, tuple)) else [value]
        for value in values:
            if not isinstance(value, str):
                continue
            in_requirements = False
            for line in value.splitlines():
                if re.fullmatch(r'\s*(?:minimum |basic |preferred )?(?:requirements|qualifications)\s*:?\s*', line, re.I):
                    in_requirements = True
                elif re.fullmatch(r'\s*(?:about us|benefits|responsibilities|about the role)\s*:?\s*', line, re.I):
                    in_requirements = False
                for sentence in re.split(r'(?<=[.!?])\s+', line):
                    collect(sentence, 4 if in_requirements or REQUIRED.search(sentence) else weight)
    if named_terms is not None:
        return weights
    return dict(sorted(weights.items(), key=lambda pair: (-pair[1], pair[0]))[:64])
