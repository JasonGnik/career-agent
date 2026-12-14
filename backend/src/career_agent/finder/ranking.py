"""Newest posting day first, then the candidate-specific fit score."""
import json
import re
from dataclasses import dataclass

from .criteria import age_days, posting_day
from .job_key import company_slug
from .salary import stated_maximum


HALF_LIFE_DAYS = 60
MAX_ADJUSTMENT = 8
FEATURES = {'Company': 'company', 'Location': 'location', 'Salary': 'salary', 'Too senior': 'seniority'}


def roles(title):
    tokens = re.findall(r'[\w+#]+', title.casefold())
    return set(zip(tokens, tokens[1:])) or set(tokens)


@dataclass(frozen=True)
class Signal:
    job_id: int
    feature: str
    value: set | str | float
    weight: float


def feature_value(job, feature):
    if feature == 'company':
        return company_slug(job['company'])
    if feature == 'location':
        return (job.get('location') or '').casefold().strip()
    if feature == 'salary':
        return stated_maximum(job.get('salary') or '', False)
    if feature == 'seniority':
        match = re.search(r'\b(senior|sr|staff|principal|lead|director|vp|head)\b', job['title'].casefold())
        return match and ('senior' if match[0] == 'sr' else match[0])
    return roles(job['title'])


def signals(db, scope, today):
    rows = db.execute("""SELECT id, feedback, note, posting, coalesce(feedback_at, created_at) AS stamp
        FROM finder_jobs WHERE scope=? AND feedback IS NOT NULL""", (scope,))
    result = []
    for row in rows:
        age = age_days(row['stamp'], today) or 0
        weight = 0.5 ** (max(0, age) / HALF_LIFE_DAYS)
        if weight < .01:
            continue
        job = json.loads(row['posting'])
        yes = row['feedback'] == 'yes'
        reason = '' if yes else row['note'].partition(' · ')[0]
        if reason == 'Other':
            continue
        feature = FEATURES.get(reason, 'similar roles')
        value = feature_value(job, feature)
        if value:
            points = 2 if yes else -2
            if reason in FEATURES or reason in ('Not interested in role', 'Bad fit'):
                points = -3
            result.append(Signal(row['id'], feature, value, weight * points))
    return result


def review_score(job, job_id, history):
    base = job.get('overall')
    if base is None or not history:
        return {}
    features = {}
    changes = {}
    for signal in history:
        if signal.job_id == job_id:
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
        else:
            match = candidate == value
        if match:
            changes[feature] = changes.get(feature, 0) + signal.weight * match
    adjustment = max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, sum(changes.values())))
    delta = round(max(-base, min(100 - base, adjustment)), 2)
    if not delta:
        return {}
    reasons = ', '.join(key for key, amount in changes.items() if amount)
    return dict(rank_score=round(base + delta, 2), rank_reason=f'{delta:+g} points from your feedback on {reasons}')


def review_sort_key(job, tie_breaker):
    day = posting_day(job.get('posted_at'))
    score = job.get('rank_score', job.get('overall'))
    return (-(day.toordinal() if day else 0), -(score if score is not None else -1), tie_breaker)
