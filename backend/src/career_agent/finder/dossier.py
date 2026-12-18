"""Project saved assessments into review chips with posting and profile context."""
import re

from ..tailoring_keywords import PHRASES, STOP, TOOLS, mentions
from .snapshot import short_excerpt, split_sections, tidy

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


def _excerpt(text, match):
    # Keep the actual requirement visible even at the end of a long paragraph.
    if len(text) > 240 and match.end() > 220:
        start = text.find(' ', match.start() - 110, match.start()) + 1
        text = '…' + text[start or match.start():]
    return short_excerpt(text)


def dossier(assessment, strengths, gaps, description, snapshot=None):
    if assessment.get('fit_key'):
        return {key: assessment.get(key) for key in ('brief', 'company_summary', 'role_summary',
                                                      'required_skills', 'preferred_skills')}
    snapshot = snapshot or {}
    brief = (assessment.get('brief') or assessment.get('summary') or snapshot.get('role_overview')
             or next(iter(snapshot.get('duties', [])), ''))
    if 'required_skills' in assessment and 'preferred_skills' in assessment:
        required, preferred = assessment['required_skills'], assessment['preferred_skills']
    else:
        brief = short_excerpt(brief, 160)
        required, preferred = _legacy_skills(assessment, strengths, gaps, description, snapshot)

    lines = [(kind, tidy(line)) for kind, heading, body in split_sections(description)
             for line in re.split(r'\n|(?<=[.!?])\s+', heading + '\n' + body) if line.strip()]
    lines += [(kind, text) for kind in ('required', 'preferred') for text in snapshot.get(kind, [])]

    checks = {c['criterion'].casefold(): c['note'].strip() for c in assessment.get('criteria_checks', [])
              if c.get('note') and c.get('source') != 'rules'}

    def explain(skill, group):
        label, status = skill['label'], skill['status']
        term = re.compile(r'(?<![\w+#])' + re.escape(label) + r'(?![\w+#])', 0 if label == 'Go' else re.I)
        note = checks.get(label.casefold())
        candidates = [(kind == group, 'experience' in text.lower(), text, match)
                      for kind, text in lines if (match := term.search(text))]
        if candidates:
            _, _, text, match = max(candidates, key=lambda row: row[:2])
            evidence = _excerpt(text, match)
        else:
            evidence = 'Finder summary: ' + short_excerpt(brief or note or label)

        strength = next((_excerpt(t, m) for t in strengths if (m := term.search(t))), None)
        gap = next((_excerpt(t, m) for t in gaps if (m := term.search(t))), None)
        if status == 'matched':
            reason = note or strength or 'Your profile shows experience with this skill.'
        elif status == 'gap':
            reason = note or gap or 'Your profile does not demonstrate the requested experience.'
        elif strength and gap:
            reason = 'Your profile shows some experience, but Finder flagged this gap. ' + gap
        else:
            reason = note or 'Your profile has too little evidence to verify this skill.'
        reason = re.sub(r'\s*\((?:facts?:\s*|experience\.|skills\.)[^)]*\)', '', reason, flags=re.I)
        return {**skill, 'evidence': evidence, 'reason': short_excerpt(reason.strip() or 'No profile details available.')}

    return dict(brief=brief, required_skills=[explain(row, 'required') for row in required],
                preferred_skills=[explain(row, 'preferred') for row in preferred])


def _legacy_skills(assessment, strengths, gaps, description, snapshot):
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

    return chips(False, 6), chips(True, 4)
