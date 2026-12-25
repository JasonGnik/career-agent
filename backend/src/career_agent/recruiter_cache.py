"""Reuse profile evidence across jobs in one workspace for the UTC day."""
from .recruiter_identity import current_identity
from .recruiter_ranking import clean, profile_person


def _text(value, limit=200):
    return ' '.join('[redacted]' if '@' in word else word for word in clean(value, limit).split())


def _profile(output, url):
    person = profile_person(output, url)
    if not person:
        return None
    employer = current_identity(output.get('profile', output))
    return {
        'linkedinUrl': url,
        'name': _text(person['name']),
        'title': _text(person['title']),
        'headline': _text(person['headline'], 300),
        'location': _text(person['location']),
        'company': _text(person['company']),
        'companyDomain': employer.get('domain'),
        'companyLinkedinUrl': employer.get('linkedin'),
        'education': [{'school': _text(row.get('school') or row.get('schoolName'))}
                      for row in person['education']],
        'experience': [{'company': _text(row.get('company') or row.get('companyName')),
                        'endDate': _text(row.get('endDate')),
                        'isCurrent': row.get('isCurrent') if isinstance(row.get('isCurrent'), bool) else None}
                       for row in person['experience']],
    }


def cached_profile(store, scope, day, url, fetch):
    cached = store.get(scope, 'monid_profile', url)
    if cached and cached['day'] == day:
        return cached['profile']
    profile = _profile(fetch(), url)
    store.put(scope, 'monid_profile', url, {'day': day, 'profile': profile})
    return profile
