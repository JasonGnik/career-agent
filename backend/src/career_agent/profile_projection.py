"""Read the same evidence as either a career profile or a PR2 application profile."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime
import re
from typing import Literal, NotRequired, TypedDict, get_args

from .applications import ApplicationProfile
from .profile_import import has_skill_name, is_linkedin_profile, residence_city

ADEQUATE_CONFIDENCE = 0.8
ContactField = Literal[
    'first_name', 'last_name', 'email', 'phone', 'phone_country', 'phone_country_code',
    'location', 'street_address', 'city', 'state', 'postal_code', 'country',
    'linkedin_url', 'github_url', 'portfolio_url', 'website',
]
CONTACT_FIELDS = set(get_args(ContactField))
COUNTRY_MAPS = {'work_authorization', 'visa_sponsorship'}
MAPPED_FIELDS = COUNTRY_MAPS | {'eeo', 'answers', 'answer_preferences'}


COUNTRY_NAMES = {'us': 'United States', 'usa': 'United States', 'united states': 'United States', 'united states of america': 'United States',
                 'uk': 'United Kingdom', 'united kingdom': 'United Kingdom'}


def country_name(value):
    compact = value.strip().lower().replace('.', '')
    return COUNTRY_NAMES.get(compact, value.strip())


class CandidateProfile(TypedDict):
    facts: list[dict]
    conflicts: dict[str, list[str]]
    memory_flags: NotRequired[list[dict]]
    values: dict
    application_profile: dict


def fact_key(field):
    if field in CONTACT_FIELDS:
        return 'identity.' + field
    if field == 'start_date':
        return 'criteria.start_date'
    return 'application.' + field


def flatten_application(profile):
    """One eligibility answer per country, so updating one never changes another."""
    flat = {}
    for field in ApplicationProfile.model_fields:
        # Recency is computed from the role dates or an explicit current company.
        # Echoing the application form must not turn that inference into a saved fact.
        if field == 'recent_company':
            continue
        value = profile.get(field)
        if field in MAPPED_FIELDS and isinstance(value, dict):
            flat.update({fact_key(field) + '.' + key: item for key, item in value.items()})
        elif value is not None and value != '' and value != {}:
            flat[fact_key(field)] = value
    return flat


def junk_skill(fact):
    return fact['key'].startswith('skills.') and not has_skill_name(fact['value'])


def usable(fact):
    if fact['status'] == 'declined':
        return fact['key'].startswith('application.eeo.') and fact['value'] == 'Decline to answer'
    return (fact['status'] == 'active' and fact['confidence'] >= ADEQUATE_CONFIDENCE
            and fact['value'] is not None and not junk_skill(fact))


def _role_history(facts):
    roles = defaultdict(lambda: defaultdict(list))
    for fact in facts:
        if fact['status'] == 'superseded' or not fact['key'].startswith('experience.'):
            continue
        _, role, attribute = fact['key'].split('.', 2)
        roles[role][attribute].append(fact)
    return roles.values()


def _current_role(roles):
    current = []
    for role in roles:
        present = [f for f in role.get('end', [])
                   if str(f['value']).casefold() in ('present', 'current', 'now', 'ongoing')]
        if any(f['status'] == 'conflict' for f in present):
            return {}
        if any(usable(f) for f in present):
            current.append({field: [f for f in rows if usable(f)] for field, rows in role.items()})
    return current[0] if len(current) == 1 else {}


def _end_bounds(value):
    """A year or month gives a range, so overlapping partial dates cannot establish order."""
    text = str(value).strip().lower()
    text = re.sub(r'^([a-z]+)\.(?=\s)', r'\1', text).replace('sept ', 'sep ')
    for fmt in ('%Y', '%Y-%m', '%m/%Y', '%b %Y', '%B %Y', '%Y-%m-%d'):
        try:
            start = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if fmt == '%Y':
            return start, date(start.year, 12, 31)
        if fmt == '%Y-%m-%d':
            return start, start
        return start, date(start.year, start.month, monthrange(start.year, start.month)[1])
    return None


def _last_employer(roles):
    dated = []
    end_facts = []
    for role in roles:
        ends = role.get('end', [])
        if not ends or not all(usable(f) for f in ends):
            return []
        bounds = {_end_bounds(f['value']) for f in ends}
        if None in bounds or len(bounds) != 1:
            return []
        earliest, latest = bounds.pop()
        dated.append((earliest, latest, role))
        end_facts.extend(ends)
    if not dated:
        return []
    dated.sort(key=lambda entry: entry[1])
    earliest, _, winner = dated[-1]
    if len(dated) > 1 and earliest <= dated[-2][1]:
        return []
    company = winner.get('company', [])
    if not company or not all(usable(f) for f in company):
        return []
    # All end dates explain why this employer is the most recent.
    return company + end_facts


def application_evidence(facts):
    """Index the evidence that actually supports each field, including current role dates."""
    evidence = defaultdict(list)
    assigned = set()
    for fact in facts:
        key = fact['key']
        if fact['status'] != 'superseded':
            assigned.add(key)
        if not usable(fact):
            continue
        category, _, field = key.partition('.')
        if key == 'criteria.start_date':
            evidence['start_date'].append(fact)
        elif ((category == 'identity' and field in CONTACT_FIELDS)
              or (category == 'application' and field.split('.')[0] in ApplicationProfile.model_fields)):
            evidence[field].append(fact)

    website = evidence.get('website', [])
    if ('identity.linkedin_url' not in assigned and len(website) == 1
            and is_linkedin_profile(website[0]['value'])):
        evidence['linkedin_url'] = website
    roles = _role_history(facts)
    role = _current_role(roles)
    for dest, attr in [('current_company', 'company'), ('current_title', 'title')]:
        if fact_key(dest) not in assigned and role.get(attr):
            # A title at a different employer does not describe the saved current role.
            company = evidence.get('current_company')
            if dest == 'current_title' and fact_key('current_company') in assigned and not company:
                continue
            if company and role.get('company') and company[0]['value'].casefold() != role['company'][0]['value'].casefold():
                continue
            evidence[dest] = role[attr] + role['end']
    if evidence.get('current_company'):
        evidence['recent_company'] = evidence['current_company']
    elif (fact_key('current_company') not in assigned or any(
            f['key'] == 'application.current_company' and f['status'] == 'declined'
            and f.get('quote', '').strip().casefold() == 'none' for f in facts)):
        if recent := _last_employer(roles):
            evidence['recent_company'] = recent
    return dict(evidence)


def application_value(path, evidence):
    value = evidence[path][0]['value']
    if path == 'city' and len(evidence.get('state', [])) == 1:
        return residence_city(value, evidence['state'][0]['value'])
    if path == 'location' and len(evidence.get('state', [])) == 1:
        first, separator, rest = value.partition(',')
        if separator:
            return residence_city(first, evidence['state'][0]['value']) + separator + rest
    return value


def project_application(facts):
    profile = {}
    evidence = application_evidence(facts)
    for path in evidence:
        field, _, subkey = path.partition('.')
        value = application_value(path, evidence)
        if subkey and field in MAPPED_FIELDS:
            profile.setdefault(field, {})[subkey] = value
        else:
            profile[field] = value
    return ApplicationProfile.model_validate(profile).model_dump()


def project_candidate(facts) -> CandidateProfile:
    facts = [f for f in facts if not junk_skill(f)]
    conflicts = {row['key']: [] for row in facts if row['status'] == 'conflict'}
    values = {}
    for row in facts:
        key = row['key']
        if key in conflicts and row['status'] != 'superseded':
            conflicts[key].append(row['id'])
        if usable(row):
            # Country names, answer labels and bullet IDs are keys within their parent.
            parts = key.split('.', 2) if key.startswith('application.') else key.split('.')
            dest = values
            for part in parts[:-1]:
                dest = dest.setdefault(part, {})
            dest.setdefault(parts[-1], row['value'])
    role = _current_role(_role_history(facts))
    previous_ids = {row['id'] for row in facts if row['status'] == 'superseded'}
    for field, attr in [('current_company', 'company'), ('current_title', 'title')]:
        key = fact_key(field)
        for row in facts:
            if row['key'] != key or not usable(row) or not role.get(attr):
                continue
            # A direct correction on the profile page resolves this advisory conflict.
            corrected_after_role = (row['source_kind'] == 'user_edit' and row['source_ref'] in previous_ids
                                    and row['created_at'] >= max(f['created_at'] for f in role[attr] + role['end']))
            if not corrected_after_role and row['value'].casefold() != role[attr][0]['value'].casefold():
                conflicts[key] = [row['id'], *(f['id'] for f in role[attr] + role['end'])]
    return CandidateProfile(facts=facts, conflicts=conflicts, values=values,
                            application_profile=project_application(facts))
