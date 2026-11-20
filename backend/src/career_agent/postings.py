"""Source-neutral posting evidence; deterministic checks do not need an LLM."""
import re
from .store import now
from .filters import check_filters, contains_term
from .search_policy import rejection_reason


def main_content(text):
    # LinkedIn's suggested jobs belong to different postings.
    return re.split(r'(?im)^\s*#{1,6}\s+(?:Similar jobs|People also viewed|Explore top content)\b', text)[0].strip()


def inspect_posting(lead, text):
    text = main_content(text)
    reason = rejection_reason(lead['url'], text, [])
    blocked = bool(re.search(r'(?i)verify (?:you are|you.re) human|captcha|security verification|access denied', text))
    # A login shell alone is not a posting. Descriptive evidence must be present.
    readable = len(text) >= 150 and bool(re.search(r'(?i)responsibilit|qualification|requirements|about the role|job description|experience|employment type|position summary|what you.ll', text))
    status = 'closed' if reason else 'unreadable' if blocked or not readable else 'page_checked'
    return {**lead, 'fetched_at': now(), 'content': text[:14000], 'truncated': len(text) > 14000,
            'read_status': status, 'rejection_reason': reason or ('Posting unavailable or login/challenge page' if status == 'unreadable' else None)}


def validated_checks(job, page, prefs):
    # Use raw source evidence as well as structured fields. A missing extracted
    # seniority field must never erase an explicit Senior title or page label.
    checks = check_filters(job, prefs)
    selected = prefs.get('experience_levels', [])
    evidence = page['title'] + '\n' + page['content']
    senior = re.search(r'(?i)\b(?:senior|sr\.?|director|vice president|principal)\b', page['title']) or re.search(r'(?is)seniority level\s*\n+\s*(?:mid.senior|director|executive)', page['content'])
    if selected and set(selected) <= {'entry', 'associate', 'internship'} and senior:
        checks.append({'filter': 'source_seniority', 'status': 'conflict', 'detail': 'Senior level explicitly appears in the source title or seniority field'})
    if page['read_status'] != 'page_checked':
        checks.append({'filter': 'posting_read', 'status': 'conflict', 'detail': page.get('rejection_reason') or 'Individual posting was not readable'})
    for keyword in [x.strip().casefold() for x in prefs.get('excluded_keywords', '').split(',') if x.strip()]:
        if contains_term(evidence, keyword):
            checks.append({'filter': 'excluded_keywords', 'status': 'conflict', 'detail': 'Excluded keyword appears in posting evidence'})
    return checks
