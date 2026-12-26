"""Rank by fit, feedback and recent publication. Use saved criteria to break ties."""
import json
import re
from collections import defaultdict
from dataclasses import dataclass

from ..applications import _write
from ..profile_facts import _replace
from ..store import now
from .criteria import age_days
from .job_key import company_slug
from .levels import RANK, posting_level
from .salary import stated_maximum
from .searches import DEFAULT_SEARCH


HALF_LIFE_DAYS = 60
MAX_ADJUSTMENT = 8
RECENT_BONUS = 20
FEATURES = {'Company': 'company', 'Location': 'location', 'Salary': 'salary', 'Too senior': 'seniority'}


def skip_reason(note):
    return (note or '').partition(' · ')[0].strip().capitalize()


def stated_roles(note):
    """Extract bounded role phrases from explicit first-person feedback."""
    text = note.split(' · ')[-1].strip().casefold().rstrip('.!')
    match = re.fullmatch(
        r"(?:(?:i(?: am|['’]m) )?not an? |(?:i )?(?:don['’]t want|do not want|avoid|no) )"
        r"([\w+#-]+(?: [\w+#-]+){0,4}?)( roles?| jobs?| positions?| titles?)?", text)
    if not match or (not match[2] and 'not a' not in text):
        return []
    phrase = match[1].removesuffix('ing') if match[1].endswith('ering') else match[1]
    return [phrase + ' roles']


def record_feedback(db, scope, job_id, source):
    row = db.execute('SELECT posting,note,job_key,employer_key,feedback FROM finder_jobs WHERE scope=? AND id=?',
                     (scope, job_id)).fetchone()
    if not row:
        return
    job = json.loads(row['posting'])
    rejected = row['feedback'] == 'no'
    quote = row['note'] or ('Skip' if rejected else 'Save')
    preferences = stated_roles(quote) if rejected else []
    kind = 'rejection' if rejected else 'approval'
    key = f'preferences.{kind}.{job_id}'
    if db.execute("SELECT 1 FROM profile_facts WHERE scope=? AND key=? AND status='active' AND quote=?",
                  (scope, key, quote)).fetchone():
        return
    value = dict(company=job['company'], title=job['title'], job_key=row['job_key'], employer_key=row['employer_key'],
                 deprioritize=preferences)
    if rejected and skip_reason(quote) == 'Too senior':
        inferred = posting_level(job)
        value.update(deprioritize_from_level=inferred.level, level_evidence=inferred.evidence)
    _replace(db, scope, dict(category='preferences', key=key, value=value, source_kind=source,
                             source_ref=f'finder-{job_id}', quote=quote, confidence=1.0), now())


def roles(title):
    tokens = re.findall(r'[\w+#]+', title.casefold())
    return set(zip(tokens, tokens[1:])) or set(tokens)


@dataclass(frozen=True)
class Signal:
    job_id: int | None
    feature: str
    value: set | str | float | bool
    weight: float
    liked: str = ''


def feature_value(job, feature, *, remembered_level=None):
    if feature.endswith(' roles') and feature != 'similar roles':
        phrase = feature.removesuffix(' roles')
        if ' ' in phrase:
            # A profession is the primary title, not a specialization of a different job.
            title = re.sub(r'^(?:(?:senior|sr|staff|principal|lead|junior|jr|associate)\.?\s+)+',
                           '', job['title'].casefold())
            return bool(re.match(re.escape(phrase) + r'(?:$|\s*[,(/–—-]|\s+(?:[ivx]+|\d+)\b)', title))
        return bool(re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', job['title'].casefold()))
    if feature == 'company':
        return company_slug(job['company'])
    if feature == 'location':
        return (job.get('location') or '').casefold().strip()
    if feature == 'salary':
        return stated_maximum(job.get('salary') or '', False)
    if feature == 'seniority':
        level = remembered_level or posting_level(job).level
        return level if level in RANK else job['title'].casefold()
    return roles(job['title'])


def feedback_rows(db, scope, search_id=DEFAULT_SEARCH):
    rows = db.execute("""SELECT j.id,j.feedback,j.note,j.posting,coalesce(j.feedback_at,j.created_at) stamp,
        m.id IS NULL enabled, json_extract(f.value,'$.deprioritize') preferences,
        json_extract(f.value,'$.deprioritize_from_level') seniority
        FROM finder_jobs j
        LEFT JOIN records m ON m.scope=j.scope AND m.kind='muted_feedback' AND m.id=cast(j.id AS TEXT)
        LEFT JOIN profile_facts f ON f.scope=j.scope AND f.key='preferences.rejection.'||j.id
            AND f.status='active' AND j.feedback='no'
        WHERE j.scope=? AND j.search_id=? AND j.feedback IS NOT NULL ORDER BY stamp DESC, j.id DESC""",
        (scope, search_id))
    for row in rows:
        job = json.loads(row['posting'])
        reason = '' if row['feedback'] == 'yes' else skip_reason(row['note'])
        feature = FEATURES.get(reason)
        if not feature or not feature_value(job, feature, remembered_level=row['seniority']):
            feature = 'similar roles'
        yield row, job, reason, feature, json.loads(row['preferences'] or '[]')


def preferences_view(store, scope, search_id=DEFAULT_SEARCH):
    with store.db() as db:
        db.execute('BEGIN')
        items = [dict(id=row['id'], title=job['title'], company=job['company'], feedback=row['feedback'],
                      note=row['note'] or '', recorded_at=row['stamp'], enabled=bool(row['enabled']),
                      features=sorted({feature, *preferences}))
                 for row, job, _, feature, preferences in feedback_rows(db, scope, search_id)]
        return dict(signals=items)


def toggle_signal(store, scope, job_id, enabled, search_id=DEFAULT_SEARCH):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM finder_jobs WHERE scope=? AND search_id=? AND id=? AND feedback IS NOT NULL',
                          (scope, search_id, job_id)).fetchone():
            raise ValueError('No feedback for that job.')
        if enabled:
            db.execute("DELETE FROM records WHERE scope=? AND kind='muted_feedback' AND id=?", (scope, str(job_id)))
        else:
            _write(db, scope, 'muted_feedback', str(job_id), {'source': 'user_edit'}, now())


def signals(db, scope, today, search_id=DEFAULT_SEARCH):
    preferences = set()
    result = []
    history = [entry for entry in feedback_rows(db, scope, search_id) if entry[0]['enabled']]
    support = defaultdict(set)
    for _, job, _, feature, explicit in history:
        if feature == 'similar roles' and not explicit:
            title = job['title'].casefold()
            for word in re.findall(r'\w{4,}', title):
                support[word].add(title)
    for row, job, reason, feature, explicit in history:
        if explicit:
            preferences.update(explicit)
            if feature != 'seniority':
                continue
        age = age_days(row['stamp'], today) or 0
        weight = 0.5 ** (max(0, age) / HALF_LIFE_DAYS)
        if weight < .01:
            continue
        value = feature_value(job, feature, remembered_level=row['seniority'])
        if value:
            points = 2 if row['feedback'] == 'yes' else -2
            if reason in FEATURES or reason in ('Not interested in role', 'Bad fit'):
                points = -3
            if feature == 'similar roles':
                words = [w for w in re.findall(r'\w{4,}', job['title'].casefold()) if len(support[w]) >= 3]
                if words:
                    feature = max(words, key=lambda w: len(support[w])) + ' roles'
                    value = True
            liked = f"{job['title']} at {job['company']}" if points > 0 else ''
            result.append(Signal(row['id'], feature, value, weight * points, liked))
    result.extend(Signal(None, feature, True, -MAX_ADJUSTMENT) for feature in sorted(preferences))
    return result


def review_score(job, job_id, history, today=None):
    base = job.get('overall')
    features = {}
    changes = {}
    liked = None
    for signal in history:
        if job_id is not None and signal.job_id == job_id:
            continue
        feature, value = signal.feature, signal.value
        if feature not in features:
            features[feature] = feature_value(job, feature)
        candidate = features[feature]
        if feature == 'similar roles':
            match = len(candidate & value) / len(candidate | value)
            if match < .5:
                continue
        elif feature == 'salary':
            match = candidate is not None and candidate <= value
        elif feature == 'seniority' and value in RANK:
            match = candidate in RANK and RANK[candidate] >= RANK[value]
        else:
            match = candidate == value
        if match:
            if signal.job_id is None:
                # An explicit preference takes precedence over inferred similarity.
                changes = {feature: signal.weight}
                break
            changes[feature] = changes.get(feature, 0) + signal.weight * match
            liked = liked or signal.liked
    adjustment = round(max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, sum(changes.values()))), 2)
    reasons = []
    if adjustment > 0 and liked:
        reasons.append(f'+{adjustment:g} points for similar roles you liked, including {liked}')
    elif adjustment:
        features = ', '.join(key for key, amount in changes.items() if amount)
        reasons.append(f'{adjustment:+g} points from your feedback on {features}')
    age = age_days(job.get('posted_at'), today) if today else None
    if age is not None and 0 <= age <= 7:
        adjustment += RECENT_BONUS
        reasons.append(f'+{RECENT_BONUS} points for a posting in the past 7 days')
    if not reasons:
        return {}
    result = dict(rank_adjustment=adjustment, rank_reason=' · '.join(reasons))
    if base is not None:
        result['rank_score'] = round(base + adjustment, 2)
    return result


def review_sort_key(job, tie_breaker, today, *, outside=False):
    age = age_days(job.get('posted_at'), today)
    unknown = age is None or age < 0
    score = job.get('rank_score')
    if score is None:
        score = job.get('overall')
    overall = job.get('overall')
    poor = overall is None or overall < 30
    return (poor, -score if score is not None else float('inf'), unknown, outside,
            -job.get('rank_adjustment', 0), job.get('rule_rank', ()), age if not unknown else 0, tie_breaker)


def prioritize_titles(titles, history):
    """Spend the first search requests on preferred titles. Keep ties stable and every branch available."""
    def priority(title):
        job = dict(title=title, company='')
        return review_score(job, None, history).get('rank_adjustment', 0)

    return sorted(titles, key=priority, reverse=True)
