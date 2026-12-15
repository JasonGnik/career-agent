"""Local evidence scores for jobs that already passed Finder's inclusion checks."""
import re
from collections import Counter
from collections.abc import Callable
from math import fsum, log, sqrt

from .constraints import US, _employment, _pay, _workplace
from .criteria import Criteria, JobRecord, LEVEL_PHRASE, LEVEL_WORDS, is_remote, years_limit
from .levels import RANK, posting_level
from .roles import role_match

Tokens = tuple[str, ...]
Similarity = Callable[[Tokens, Tokens], float]
_WORD = re.compile(r'\.net\b|\w+(?:\.\w+)*(?:\+\+|#)?')
_CONNECTORS = {'and', 'of', 'the', 'for', 'in', 'to', 'a', 'an'}
_MENTION = 0.15
_INCIDENTAL = re.compile(
    r'\b(?:(?:(?:work|partner|interact)(?:s|ing)?|(?:collaborat|coordinat|liais)(?:es?|ing)) (?:closely )?with|'
    r'report(?:s|ing)? to|alongside|our (?:clients|customers|partners)|about us|'
    r'no (?:prior )?experience)\b', re.I)
_CLAUSE_BREAK = re.compile(r'[!?;\n•]|\.(?=\s|$)|(?=' + _INCIDENTAL.pattern + ')', re.I)
_DUTY = re.compile(
    r"\b(?:you(?: will|['’]ll| are)|as (?:a|an|our)|responsibilit(?:y|ies)|duties|"
    r"responsible for|required|requirements|must have|what you|own|manage|deliver|perform|we (?:are looking for|seek))\b", re.I)


def _tokens(text: str) -> Tokens:
    return tuple(_WORD.findall(text.casefold()))


def _clauses(description: str) -> list[tuple[Tokens, float]]:
    # Keep duties before "collaborate with ..." separate from the other team.
    clauses = []
    for part in _CLAUSE_BREAK.split(description):
        words = _tokens(part)
        if not words:
            continue
        if _INCIDENTAL.match(part) or 'not required' in part.casefold():
            weight = _MENTION
        else:
            weight = 0.85 if _DUTY.search(part) else 0.55
        clauses.append((words, weight))
    return clauses


def _role(text: str) -> Tokens:
    words = _tokens(LEVEL_PHRASE.sub(' ', text))
    return tuple(w for w in words if w not in LEVEL_WORDS and w not in _CONNECTORS) or words


def _function(word: str) -> str:
    """Compare occupational nouns to duties, e.g. planners and planning."""
    if len(word) > 4 and not word.endswith(('ss', 'ics')):
        word = word.removesuffix('s')
    if len(word) >= 6 and word.endswith(('ing', 'er')) and not word.endswith('eer'):
        stem = word.removesuffix('ing') if word.endswith('ing') else word[:-2]
        return stem[:-1] if stem[-1] == stem[-2] else stem
    return word


def _contains(query: Tokens, words: Tokens) -> bool:
    return any(words[i:i + len(query)] == query for i, word in enumerate(words) if word == query[0])


def _phrase(query: Tokens, words: Tokens) -> float:
    if _contains(query, words):
        return 1.0
    coverage = len(set(query).intersection(words)) / len(set(query))
    return 0.8 * coverage ** 2


def _tfidf(documents: list[Tokens]) -> Similarity:
    """Binary TF, smoothed IDF and cosine over one posting's title and clauses."""
    counts = Counter(term for doc in documents for term in set(doc))

    def norm_squared(terms: set[str]) -> float:
        return fsum((1 + log((1 + len(documents)) / (1 + counts[t]))) ** 2 for t in sorted(terms))

    def cosine(query: Tokens, words: Tokens) -> float:
        q, d = set(query), set(words)
        if not q & d:
            return 0.0
        return norm_squared(q & d) / sqrt(norm_squared(q) * norm_squared(d))

    return cosine


def _confidence(job: JobRecord, criteria: Criteria) -> float:
    """Discount only selected constraints. Missing evidence stays close to confirmed fit."""
    checks: list[bool | None] = []
    selected = RANK.keys() & criteria.experience_levels
    limit = years_limit(criteria)
    if selected or limit is not None:
        level = posting_level(job)
        if selected:
            stated = level.stated_level
            accepted = stated in selected or (stated == 'Entry' and 'Associate' in selected)
            checks.append(accepted if stated else None)
        if limit is not None:
            years = level.years
            if years is None:
                checks.append(None)
            elif years > limit:
                checks.append(False)
            elif criteria.experience_years is not None and years > criteria.experience_years:
                # Within tolerance, but not yet covered by the user's stated experience.
                checks.append(None)
            else:
                checks.append(True)

    workplace = (criteria.local_workplace is not None or bool(criteria.locations)
                 or not criteria.remote_ok or is_remote(job))
    ceiling = criteria.associate_pay_ceiling if criteria.entry_or_associate_only else None
    if workplace or criteria.salary_min or ceiling:
        (met, _), sites = _workplace(job, criteria)
        if workplace:
            checks.append(met)
        if criteria.salary_min or ceiling:
            low, high = _pay(job, {site.country for site in sites} == {US})
            if criteria.salary_min:
                # A band crossing the requested floor is possible, not guaranteed.
                if high is not None and high < criteria.salary_min:
                    checks.append(False)
                else:
                    checks.append(True if low is not None and low >= criteria.salary_min else None)
            if ceiling:
                checks.append(low < ceiling if low is not None else None)
    if criteria.employment_types:
        checks.append(_employment(job, criteria.employment_types)[0])

    # A contradiction cannot be averaged away by unrelated confirmed details.
    return 0.5 ** checks.count(False) * 0.95 ** checks.count(None)


def _score(job: JobRecord, criteria: Criteria, matches: Tokens, unknowns: Tokens,
           skills: Tokens, *, tfidf: bool) -> int:
    title = _role(job.title)
    clauses = _clauses(job.description)
    functions = [(tuple(map(_function, words)), weight) for words, weight in clauses]
    title_function = tuple(map(_function, title))
    similarity = _tfidf([title_function, *(words for words, _ in functions)]) if tfidf else _phrase

    def role_fit(query: Tokens) -> float:
        function = tuple(map(_function, query))
        direct = similarity(function, title_function)
        if query != title:
            direct *= 0.9 if title[-len(query):] == query else 0.7
        duties = max((weight * similarity(function, words) for words, weight in functions), default=0.0)
        return max(direct, duties)

    def skill_fit(query: Tokens) -> float:
        if query in listed or _contains(query, title_words):
            return 1.0
        return max((0.2 if weight == _MENTION else 1.0 for words, weight in clauses
                    if _contains(query, words)), default=0.0)

    title_words = _tokens(job.title)
    listed = {_tokens(skill) for skill in job.skills if skill}
    roles = {_role(r) for r in [*criteria.target_roles, *criteria.seed_titles]} - {()}
    terms = {_tokens(s) for s in skills} - {()}
    required = {_tokens(s) for s in criteria.must_have_keywords} - {()}
    known = {s.strip().casefold() for s in matches if s.strip()}
    pending = {s.strip().casefold() for s in unknowns if s.strip()} - known

    # Normalize over configured dimensions. An unresolved check carries half credit.
    parts: list[tuple[int, float]] = []
    if roles:
        relevance = max(map(role_fit, roles))
        if relevance < 1:
            # The occupational matcher recognizes aliases and actions without a title phrase.
            duties = '. '.join(' '.join(words) for words, weight in clauses if weight != _MENTION)
            targets = criteria.seed_titles or criteria.target_roles
            matched, _ = role_match(job.title, duties, targets)
            if matched is not None:
                relevance = (relevance + float(matched)) / 2
        parts.append((60, relevance))
    if terms:
        parts.append((25, fsum(map(skill_fit, sorted(terms))) / len(terms)))
    if required or known or pending:
        confirmed = fsum(map(skill_fit, sorted(required))) + len(known)
        total = len(required) + len(known) + len(pending)
        parts.append((15, (confirmed + 0.5 * len(pending)) / total))
    if not parts:
        return 0
    fit = sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    return round(100 * fit * _confidence(job, criteria))


def fit_score(job: JobRecord, criteria: Criteria, matches: tuple[str, ...], unknowns: tuple[str, ...],
              skills: tuple[str, ...] = ()) -> int:
    """Score direct role phrases, skills and explicit checks without filtering."""
    return _score(job, criteria, matches, unknowns, skills, tfidf=False)


def tfidf_fit_score(job: JobRecord, criteria: Criteria, matches: tuple[str, ...], unknowns: tuple[str, ...],
                    skills: tuple[str, ...] = ()) -> int:
    """Offline alternative changing only the role similarity function."""
    return _score(job, criteria, matches, unknowns, skills, tfidf=True)
