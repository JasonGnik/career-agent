"""Review-only company drafts from the saved public posting and a candidate citation."""
import re

from .application_judgment import normalize
from .apply_deck import KIND, _card, can_write_drafts, missing, transition, web_fill_supported
from .ats_drafting import Answer
from .ats_schema import ApplicationForm
from .deck_answers import cover_field, motivation_question
from .deck_choices import sensitive_question
from .deck_writing import prohibits_writing
from .posting_guard import clean_posting
from .profile_facts import profile_facts
from .profile_projection import usable


def is_company_prompt(field, company=''):
    if cover_field(field):
        return False
    q = normalize(field.label + ' ' + clean_posting(field.description)[0])
    name = normalize(company)
    named = bool(name and re.search(rf'\b{re.escape(name.split()[0])}\b', q))
    familiar = re.search(r'\bfamiliar(?:ity)?\b|\b(?:know|heard) (?:of|about) (?!you)\b', q)
    if familiar:
        if re.search(r'\b(?:where|how|channel|medium|referr\w*)\b.*\bheard about\b', q) and 'familiar' not in q:
            return False
        return bool(named or re.search(
            r'\b(?:our company|our products?|our mission|our business|us|as a company|before (?:seeing|applying))\b',
            q[familiar.start():]))
    if re.search(r'\b(?:what motivated you to apply|have you (?:checked out|used|tried) our)\b', q):
        return True
    if re.search(r"\bwhy (?:you(?:.re| are)|are you) (?:interested in|excited about) (?:this|our) (?:specific )?(?:role|position|company|opportunity)\b", q):
        return True
    if motivation_question(field, company):
        return bool(named or not name or re.search(
            r'\b(?:why us|(?:this|our) (?:company|role|position|job|opportunity)|join|apply|working at|'
            r'working for|work for|work at|(?:work|working|join us) here|team|mission|appealing|our products?)\b', q))
    return bool(re.search(
        r'\b(?:why (?:(?:do )?you want to (?:join|work|be a part)|are you applying)|'
        r'what (?:interests|draws|excites) you (?:about|to) this role|'
        r'what appeals to you about joining|(?:your|you) (?:interest in|motivations? to join)|'
        r'what about .* (?:caught your attention|made you decide to apply)|'
        r'(?:mission|values?) .*resonates? with you|pulling you to|our work .*matter to you|'
        r'fit in your career)\b', q)
        or name and re.match(rf'why {re.escape(name)}(?:\b|$)', q)
        or not name and re.fullmatch(r'why [\w.&+ -]{1,45}\?', q))


# Each opening needs both a posting excerpt and a related piece of work.
_HEALTH = r'healthcare|health care|clinicians?|patients?|hospitals?|health systems'
_THEMES = [
    (_HEALTH, r'hospitals?|clinical|healthcare',
     'make everyday work easier for the people delivering care'),
    (r'implementation|go[ -]live|deployments?|customer onboarding', r'implementation|go[ -]live|deployments?|customer onboarding',
     'help teams spot the problems that only surface when a project moves from planning to rollout'),
    (r'dashboards?|reporting(?! to)|analytics|data analysis', r'dashboards?|reporting|analytics|data analysis',
     'make it easier for people to find the data they need to make a decision'),
    (r'campaigns?|product marketing|user acquisition|audience growth', r'campaigns?|product marketing|user acquisition|audience growth',
     'test which messages reach the right people and turn their interest into action'),
    (r'python|automation|automate|workflows?|algorithms?|machine learning|software engineering|ai agents?', r'python|automat\w+|workflows?|algorithms?',
     'build tools that take repetitive steps out of a workflow'),
    (r'project management|project managers?|program managers?|cross.functional|stakeholders?|planning|operations|renewals?',
     r'project|coordinat\w+|directed|managed', 'bring teams together around a plan and keep the work moving'),
    (r'testing|quality assurance', r'testing|quality assurance|vendors?',
     'catch issues during testing before they affect customers'),
]


_SUBJECT = re.compile(
    r'\b(?:health(?:care| care) (?:providers|technology)|clinical AI|mental health care|health systems|'
    r'AI (?:agents?|models?|systems?|orchestration|research|safety|tools?|applications?)|'
    r'government services|financial crime|commercial insurance|higher education|education|'
    r'machine learning|design tools|payments|data security|data analysis|financial services|'
    r'networking infrastructure|cybersecurity|digital products|customer support|'
    r'workflow automation|public transportation|electric aviation|language learning|'
    r'business planning|software engineering|food supply|homelessness|product development)\b', re.I)


def _proposal(job, posting, facts):
    subject = _SUBJECT.search(posting[:800])
    for work, experience, goal in _THEMES:
        match = re.search(rf'\b(?:{work})\b', posting, re.I)
        if not match or (match.start() > 900 and work == _HEALTH):
            continue
        quote = posting[max(0, match.start() - 90):match.end() + 90]
        if re.search(r'\b(?:dental|benefits|medical coverage|insurance|401k|disability|paid leave|'
                     r'coverage for|equal opportunity|regardless|preferred qualifications)\b', quote, re.I):
            continue
        for fact in facts:
            bullet = fact['value']
            if not re.search(rf'\b(?:{experience})\b', bullet, re.I):
                continue
            action = bullet[0].lower() + bullet[1:].rstrip('.')
            source = dict(id='posting', source_kind='posting', source_ref=job['company'],
                          source_url=job.get('employer_url') or job['url'], quote=quote)
            evidence = [source]
            context = f"At {job['company']}, I’d like to {goal}."
            if subject:
                context = f"The part of {job['company']}’s posting about {subject[0]} caught my eye. I’d like to {goal}."
                if subject[0] not in quote:
                    excerpt = posting[max(0, subject.start() - 50):subject.end() + 50]
                    evidence.append({**source, 'id': 'posting.topic', 'quote': excerpt})
            text = f"{context} I {action}."
            citation = {k: fact[k] for k in ('id', 'key', 'source_kind', 'source_ref', 'quote')}
            return Answer(value=text, source='model draft', needs_review=True, evidence=[*evidence, citation],
                          reason='Draft from the public posting and your background. Review the proposed motivation.')


def _eligible(field, job, answer):
    if (field.type not in ('text', 'textarea') or field.file_upload or field.alternative_group
            or answer.get('value') or answer.get('source')
            or not is_company_prompt(field, job['company']) or sensitive_question(field, model_draft=True)):
        return False
    question, flagged = clean_posting(field.label + ' ' + field.description)
    return not flagged and not re.search(
        r'\b(?:familiar(?:ity)?|(?:know|heard) (?:of|about) (?!you)|(?:checked out|tried|used) our|previously|before seeing)\b',
        normalize(question).removeprefix('based on what you know about '))


def draft_companies(store, scope):
    facts = []
    for f in profile_facts(store, scope):
        if (usable(f) and f['key'].startswith('experience.') and '.bullet.' in f['key']
                and isinstance(f['value'], str) and f['value'] in ' '.join((f.get('quote') or '').split())
                and not clean_posting(f['value'])[1]):
            bullet = re.split(r'(?<=\.)\s+', f['value'])[0]
            if re.fullmatch(r'(?:Built|Led|Managed|Launched|Grew|Created|Developed|Designed|Implemented|'
                              r'Coordinated|Delivered|Improved|Automated|Reduced|Increased) [^!?\n]{12,240}', bullet):
                facts.append({**f, 'value': bullet, 'quote': bullet})
    count = 0
    if not facts:
        return dict(fields=count)
    for card in store.all(scope, KIND):
        job = card['job']
        if (card['status'] not in ('ready', 'needs_you') or job.get('posting_flag') or not card.get('form')
                or not web_fill_supported(job, card['form'], card['answers'])):
            continue
        form = ApplicationForm.model_validate(card['form'])
        fields = [f for f in form.fields if _eligible(f, job, card['answers'][f.id])]
        if not fields:
            continue
        posting, flagged = clean_posting(job.get('description'))
        questions = [f.label + ' ' + f.description for f in form.fields]
        if (flagged or prohibits_writing(posting, questions) or re.search(
                r"\b(?:no|(?:don.t|do not|must not|please avoid|refrain from) (?:use|using)) "
                r"(?:generative )?(?:ai|chatgpt|llms?)\b", ' '.join([posting, *questions]), re.I)):
            continue
        proposal = _proposal(job, posting, facts)
        if not proposal:
            continue
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = _card(db, scope, card['finder_id'])
            if (current['version'] != card['version'] or not can_write_drafts(db, scope, current, include_offline=True)
                    or not db.execute("SELECT 1 FROM profile_facts WHERE scope=? AND id=? AND status='active'",
                                      (scope, proposal.evidence[-1]['id'])).fetchone()):
                continue
            targets = {f.id for f in fields}
            citations = [c for c in current.get('citations', []) if c.get('target') not in targets]
            for field in fields:
                current['answers'][field.id] = proposal.model_dump()
                citations.append(dict(target=field.id, text=proposal.value, review_issue='',
                                      fact_ids=[row['id'] for row in proposal.evidence]))
            blanks = missing(form, current['answers'])
            transition(db, scope, current, 'needs_you' if blanks else 'ready', missing=blanks, citations=citations)
            count += len(fields)
    return dict(fields=count)
