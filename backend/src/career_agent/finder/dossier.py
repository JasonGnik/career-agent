"""Compact skill evidence for assessments saved before Finder emitted structured skills."""
import re

from ..tailoring_keywords import PHRASES, STOP, TOOLS, mentions
from .snapshot import short_excerpt

# Only show skill names supported by both the posting and the assessment. Candidate
# evidence in an old strength can mention tools the employer never asked for.
_TERMS = (*TOOLS, *PHRASES, 'APIs', 'API', 'SDK', 'LLM', 'RAG', 'GCP', 'Azure', 'SaaS', 'CRM',
          'Salesforce', 'enterprise integration', 'authentication', 'system design', 'systems design',
          'software engineering', 'production software', 'cloud', 'dashboards', 'data integration',
          'data analytics', 'technical sales', 'client discovery', 'customer discovery', 'implementation',
          'deployment', 'customer-facing', 'client-facing', 'onboarding', 'troubleshooting', 'leadership',
          'communication', 'mentoring', 'forecasting', 'financial modeling', 'budgeting', 'negotiation',
          'business development', 'account management', 'consulting', 'operations', 'founder experience',
          'technical demos', 'prototyping', 'technical discovery', 'user testing', 'documentation',
          'project delivery', 'product engineering', 'sales engineering', 'applied AI', 'technical support')
_SKILL = re.compile(r'(?<![\w+#])(?:' + '|'.join(map(re.escape, _TERMS)) + r')(?![\w+#])', re.I)
_PREFERRED = re.compile(r'\b(?:prefer\w*|bonus|nice[- ]to[- ]have|optional|a plus)\b', re.I)
_NONSKILL = re.compile(r'^(?:role match|minimum annual salary|location|posted within|up to \d+ years)', re.I)
# An open vocabulary for domain phrases (e.g. "inventory management", "risk analysis").
_PHRASE = re.compile(r'\b([a-z][\w-]+) (?:analysis|testing|scripts|engineering|modeling|management|'
                     r'integration|strategy|operations|design|planning|research|delivery|sales)\b', re.I)
_GENERIC = STOP | {'direct', 'hands-on', 'full-time', 'deployed', 'achieving', 'client-facing', 'customer-facing'}


def _labels(text):
    for match in _SKILL.finditer(text):
        if match[0].casefold() != 'go' or match[0] == 'Go':
            yield match[0]
    for match in _PHRASE.finditer(text):
        if match[1].casefold() not in _GENERIC and len(match[0]) <= 32:
            yield match[0]


def dossier(assessment, strengths, gaps, description, snapshot=None):
    snapshot = snapshot or {}
    brief = (assessment.get('brief') or assessment.get('summary') or snapshot.get('role_overview')
             or next(iter(snapshot.get('duties', [])), ''))
    if 'required_skills' in assessment and 'preferred_skills' in assessment:
        return dict(brief=brief, required_skills=assessment['required_skills'],
                    preferred_skills=assessment['preferred_skills'])

    preferred_text = '\n'.join(snapshot.get('preferred', []))
    skills = {}

    def add(label, status, preferred):
        key = label.casefold()
        if key in skills:
            existing, optional = skills[key]
            preferred |= optional
            if existing['status'] != status:
                status = 'neutral'
        skills[key] = ({'label': label[:1].upper() + label[1:], 'status': status},
                       preferred or mentions(preferred_text, label))

    for check in assessment.get('criteria_checks', []):
        label = check['criterion']
        if (check.get('source') != 'rules' and not _NONSKILL.match(label)
                and len(label.split()) <= 4 and len(label) <= 32 and not label.endswith('.')):
            add(label, {True: 'matched', False: 'gap', None: 'neutral'}[check['met']],
                bool(_PREFERRED.search(check.get('note', ''))))
    for items, status in ((strengths, 'matched'), (gaps, 'gap')):
        for text in items:
            requirement = re.split(r'\b(?:which|whereas|while|matches|aligns|fits)\b|[;(]', text, 1, flags=re.I)[0]
            for label in _labels(requirement):
                if not description or mentions(description, label):
                    add(label, status, bool(_PREFERRED.search(text)))
    for group in ('required', 'preferred'):
        for bullet in snapshot.get(group, []):
            for label in _labels(bullet):
                if label.casefold() not in skills and mentions(bullet, label):
                    add(label, 'neutral', group == 'preferred')

    def chips(preferred, limit):
        rows = [row for row, optional in skills.values() if optional == preferred]
        matches = [row for row in rows if row['status'] == 'matched']
        missing = [row for row in rows if row['status'] == 'gap']
        unknown = [row for row in rows if row['status'] == 'neutral']
        # Preserve at least one gap when a long list of matches would hide it.
        return (matches[:limit - bool(missing)] + missing + unknown)[:limit]

    return dict(brief=short_excerpt(brief, 160), required_skills=chips(False, 6), preferred_skills=chips(True, 4))
