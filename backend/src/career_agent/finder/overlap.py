"""Order candidates by local profile overlap before spending a judgment slot."""
import re
from math import sqrt

from .criteria import JobRecord
from .preferences import FinderPreferences


def terms(text):
    return set(re.findall(r'\b[^\W\d_]{2,}\b', text.casefold())) - {'and', 'for', 'the', 'of', 'in', 'to', 'with'}


def overlap_key(facts, preferences: FinderPreferences):
    """Use selected, redacted judge facts. A missing profile preserves the source order."""
    evidence = [f['value'] for f in facts if isinstance(f.get('value'), str)
                and (f.get('key', '').startswith('skills.') or
                     f.get('key', '').startswith('experience.') and f['key'].endswith('.title'))]
    profile = terms(' '.join(evidence + preferences.career_goals + preferences.behavioral_preferences))

    def similarity(text):
        words = terms(text)
        return len(words & profile) / sqrt(len(words)) if words else 0

    def score(job: JobRecord):
        return similarity(job.title) + similarity(job.description) if profile else 0

    return score
