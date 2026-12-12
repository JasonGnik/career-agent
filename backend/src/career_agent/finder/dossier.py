"""Compact skill evidence for assessments saved before Finder emitted structured skills."""
import re

from ..tailoring_keywords import PHRASES, TOOLS
from .snapshot import short_excerpt

# Older assessments mix job requirements, candidate evidence and search filters. Only
# extract known terms from prose, never cut an arbitrary sentence into a label.
_TERMS = (*TOOLS, *PHRASES, 'APIs', 'API', 'SDK', 'LLM', 'RAG', 'GCP', 'Azure', 'SaaS', 'CRM',
          'Salesforce', 'enterprise integration', 'authentication', 'system design', 'systems design',
          'software engineering', 'production software', 'cloud', 'dashboards', 'data integration',
          'data analytics', 'technical sales', 'client discovery', 'customer discovery', 'implementation',
          'deployment', 'customer-facing', 'client-facing', 'onboarding', 'troubleshooting', 'leadership',
          'communication', 'mentoring', 'forecasting', 'financial modeling', 'budgeting', 'negotiation',
          'business development', 'account management', 'consulting', 'operations', 'founder experience')
_SKILL = re.compile(r'(?<![\w+#])(?:' + '|'.join(map(re.escape, _TERMS)) + r')(?![\w+#])', re.I)
_PREFERRED = re.compile(r'\b(?:prefer\w*|bonus|nice[- ]to[- ]have|optional|a plus)\b', re.I)
_NONSKILL = re.compile(r'^(?:role match|minimum annual salary|location|posted within|up to \d+ years)', re.I)


def dossier(assessment, strengths, gaps, snapshot=None):
    snapshot = snapshot or {}
    brief = (assessment.get('brief') or assessment.get('summary') or snapshot.get('role_overview')
             or next(iter(snapshot.get('duties', [])), ''))
    if 'required_skills' in assessment and 'preferred_skills' in assessment:
        return dict(brief=brief, required_skills=assessment['required_skills'],
                    preferred_skills=assessment['preferred_skills'])

    preferred_text = ' '.join(snapshot.get('preferred', [])).casefold()
    skills = {}

    def add(label, status, preferred):
        key = label.casefold()
        if key in skills and skills[key][0]['status'] != status:
            status = 'neutral'
        skills[key] = ({'label': label, 'status': status}, preferred or key in preferred_text)

    for check in assessment.get('criteria_checks', []):
        label = check['criterion']
        if (check.get('source') != 'rules' and not _NONSKILL.match(label)
                and len(label.split()) <= 4 and len(label) <= 32 and not label.endswith('.')):
            add(label, {True: 'matched', False: 'gap', None: 'neutral'}[check['met']], False)
    for items, status in ((strengths, 'matched'), (gaps, 'gap')):
        for text in items:
            requirement = re.split(r'\b(?:which|whereas|while|matches|aligns|fits)\b|[;(]', text, 1, flags=re.I)[0]
            for term in _SKILL.finditer(requirement):
                label = term[0]
                if label.casefold() == 'go' and label != 'Go':
                    continue
                add(label[:1].upper() + label[1:], status, bool(_PREFERRED.search(text)))
    for group in ('required', 'preferred'):
        for bullet in snapshot.get(group, []):
            for term in _SKILL.finditer(bullet):
                if term[0].casefold() not in skills and term[0] != 'go':
                    add(term[0][:1].upper() + term[0][1:], 'neutral', group == 'preferred')

    def chips(preferred, limit):
        rows = [row for row, optional in skills.values() if optional == preferred]
        return sorted(rows, key=lambda row: row['status'] == 'neutral')[:limit]

    return dict(brief=short_excerpt(brief, 160), required_skills=chips(False, 6), preferred_skills=chips(True, 4))
