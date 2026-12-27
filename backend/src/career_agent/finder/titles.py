"""Compare employer titles without changing the user's saved search terms."""
import re

# PM can mean project, product or program manager. The picker disambiguates it.
_ABBREVIATIONS = {
    'sr': 'senior', 'jr': 'junior', 'mgr': 'manager',
    'tpm': 'technical program manager', 'csm': 'customer success manager',
    'fde': 'forward deployed engineer', 'fdse': 'forward deployed software engineer',
    'tam': 'technical account manager', 'swe': 'software engineer',
    'sre': 'site reliability engineer', 'rn': 'registered nurse',
    'sdr': 'sales development representative', 'bdr': 'business development representative',
}


def title_phrase(text: str) -> str:
    words = re.findall(r'[\w+#]+', text.casefold().replace('.', ''))
    return ' '.join(_ABBREVIATIONS.get(word, word) for word in words)


def matching_title(title: str, roles: list[str]) -> str | None:
    name = f' {title_phrase(title)} '
    return next((role for role in roles if (phrase := title_phrase(role)) and f' {phrase} ' in name), None)


def role_matcher(criteria, query=()):
    """Use the entire search even when the source splits titles across pages."""
    from .facts import job_families

    roles = criteria.target_roles or ([query] if isinstance(query, str) else list(query))
    if not criteria.include_adjacent:
        return lambda title, description='': bool(matching_title(title, roles))
    terms = list(dict.fromkeys([*roles, *criteria.seed_titles]))
    families = criteria.profile.families
    wanted = set(families.wanted or families.nearby)
    general = wanted - {'implementation_onboarding', 'forward_deployed_engineer'}

    def matches(title, description=None):
        if matching_title(title, terms) or general.intersection(job_families(title)):
            return True
        name = title_phrase(title)
        if 'forward_deployed_engineer' in wanted:
            if re.search(r'\bforward deploy(?:ed|ment)\b.*\b(?:engineer|engineering|developer|strategist)\b', name):
                return True
            if 'architect' in name and (description is None or re.search(r'forward[ -]deployed', description, re.I)):
                return True
        if 'implementation_onboarding' in wanted:
            if re.search(r'\b(?:implementation|onboarding) (?:consultant|lead|specialist|manager|engineer)\b', name):
                return True
            if 'professional services' in name and 'sales' not in name:
                if re.search(r'\b(?:consultant|engineer|lead|specialist)\b', name):
                    return True
                if 'manager' in name:
                    if description and re.search(
                            r'\b(?:(?:sell(?:s|ing)? (?:of )?|sales of )(?:professional )?services|services? sales|'
                            r'(?:pricing|sales) quotas?|revenue targets?)\b',
                            description, re.I):
                        return False
                    return description is None or bool(re.search(r'\b(?:delivery|deliver)\b', description, re.I)
                                                       and re.search(r'\bimplementation', description, re.I))
            if re.search(r'\b(?:integration engineer|technical solutions engineer)\b', name):
                return description is None or bool(re.search(r'\b(?:customers?|clients?|users?)\b', description, re.I)
                            and re.search(r'\b(?:integrat\w+|implement\w+)\b', description, re.I))
        return False

    return matches
