"""Match prior employment against this applicant's cited work history."""
import re

from .application_judgment import normalize
from .ats_consent import human_only
from .ats_drafting import Answer
from .deck_profile_answers import evidence_rows

HISTORY = re.compile(
    r'(?:have you (?:(?:ever|previously|formerly|currently) )*(?:worked|consulted|'
    r'been (?:(?:previously|formerly) )?employed|been an? (?:employee|contractor|intern))|'
    r'(?:are|were) you (?:(?:previously|formerly) )*(?:employed|'
    r'an? (?:(?:former|previous) )?(?:employee|worker|(?:independent )?contractor))|'
    r'previously employed)'
    r'(?: as an? (?:employee|worker|(?:independent )?contractor|intern))?'
    r'(?: (?:by|at|for|of|with) (?P<target>.+?)| (?P<here>here))')
THIS_EMPLOYER = {
    'us', 'here', 'our company', 'our organization', 'our organisation', 'this company', 'this employer',
    'this organization', 'this organisation',
}
RELATED = re.compile(r'\b(?:subsidiar\w*|affiliat\w*|acquired|merged|entities|parent compan\w*|'
                     r'partner compan\w*|branch offices?|agency representing|formerly|community|group of companies)\b')
NEVER = re.compile(r'(?:no[, -]+)?(?:i (?:have )?)?(?:never|not) (?:worked (?:at|for)|been employed by) (.+)')


def company_name(name):
    words = re.findall(r'\w+', normalize(name))
    while len(words) > 1 and words[-1] in ('inc', 'llc', 'limited', 'ltd', 'corp', 'corporation', 'plc'):
        words.pop()
    return ' '.join(words)


def named_employer(target, label):
    # "At" and "for" introduce adverbial phrases too. Require evidence of a proper
    # name when the target isn't the company posting the job.
    if target in ('scale', 'free', 'night', 'home'):
        return False
    original = re.search(r'\b' + re.escape(target), label, re.I)
    return original is not None and any(c.isupper() for c in original.group())


def employment_targets(field, company, negative):
    question, _, tail = normalize(field.label).partition('?')
    if re.search(r'\b(?:interview\w*|applied|applying|relatives?|family|government|years?|experience|'
                 r'clearance|authori[sz]ation|sponsorship|citizen\w*|work visa|non[ -]?compete|conflict of interest|'
                 r'sign(?:ed|ing)?|nda|and (?:have|can|are|do|will|would) you)\b',
                 question + ' ' + normalize(field.description)):
        return set()
    if question in ('are you a former employee', 'are you a previous worker'):
        return {company_name(company)}
    if negative and 'employment history' in question:
        target = negative[1]
    else:
        if tail.strip() and not re.match(r'\s*(?:if yes|this (?:could )?include|\(?current (?:.+ )?employees|\(check all that apply\))', tail):
            return set()
        question = re.sub(r'^(?:are|do) you (?:currently(?: work for)?|now),? or have you ', 'have you ', question)
        question = re.sub(r'^are you (?:currently|now) or (?:were you )?', 'are you ', question)
        question = re.sub(r'^are you a current contractor or were you ', 'were you ', question)
        question = re.sub(r'worked (?:at|for) or consulted for|been employed by or worked directly for', 'worked for', question)
        if 'worked with ' in question and not re.search(r'\b(?:employee|contractor|intern)\b', question):
            return set()
        if re.match(r'^are you (?:employed|an? (?:employee|worker|contractor)) ', question):
            return set()
        match = HISTORY.fullmatch(question.rstrip('. ').removesuffix(' before'))
        if not match:
            return set()
        target = match['target'] or 'here'
        target = re.split(r',? (?:before|as (?:an? |full)|including|in (?:any capacity|the past)|'
                          r'in the following capacities|at any other time|\(including)\b', target, maxsplit=1)[0]
        target = target.removesuffix(' or contracted to provide services to ' + normalize(company))
        if target in THIS_EMPLOYER:
            target = company
        elif company_name(target) != company_name(company) and not RELATED.search(target) and (
                not named_employer(target, field.label)
                or re.match(r'^(?:an?|any|other|the following|one of|least) ', target)
                or re.search(r'\b(?:startups?|companies|clients?|customers?|competitors?|nonprofits?|'
                             r'organizations?|employers?|industry|public sector|have you|are you|do you)\b', target)):
            return set()
    names = re.split(r'[,;]\s*(?:or )?|\s+(?:or|and/or)\s+|\s*/\s*', target.removeprefix('either '))
    return {company_name(name) for name in names if name and name not in ('inc.', 'llc')}


def uncertain_match(names, targets):
    aliases = {'x', 'twitter'}
    if aliases & names and aliases & targets:
        return True
    for name in names:
        for target in targets:
            if min(len(name), len(target)) >= 2 and (target in name or name in target):
                return True
            shared = set(name.split()) & set(target.split())
            if any(len(word) >= 3 or word == 'x' for word in shared):
                return True
    return False


def previous_employer_answer(field, company, profile, cfg, facts):
    if (field.type not in ('boolean', 'single_select', 'multi_select') or field.survey
            or not re.search(r'worked|employ|consulted|contractor|intern', field.label, re.IGNORECASE) or human_only(field)):
        return None
    options = [(normalize(o.label).rstrip('.'), o.value) for o in field.options if o.value]
    negative = next((m for label, _ in options if (m := NEVER.fullmatch(label))), None)
    targets = employment_targets(field, company, negative)
    if not targets:
        return None
    rows = [row for row in facts if row['key'].startswith('experience.') and row['key'].endswith('.company')
            and isinstance(row['value'], str) and row['value'].strip()]
    for key in ('previous_employers', 'current_company', 'recent_company'):
        names = cfg.previous_employers if key == 'previous_employers' else [profile.get(key)]
        for name in filter(None, names):
            rows.append({'key': key, 'value': name, 'quote': name, 'source_kind': 'apply_profile', 'source_ref': key})
    if not rows:
        return None
    matched = [row for row in rows if company_name(row['value']) in targets]
    source = 'profile.previous_employers'
    evidence = evidence_rows(matched or rows)
    if not matched:
        if not any(row['key'].startswith('experience.') or
                   row['key'] == 'previous_employers' and not cfg.use_example_answers for row in rows):
            return None
        names = {company_name(row['value']) for row in rows}
        if (uncertain_match(names, targets) or not all(targets)
                or RELATED.search(normalize(field.label + ' ' + field.description))):
            return Answer(source=source, evidence=evidence, reason='Confirm which employers or related companies are covered.')
    reply = 'Yes' if matched else 'No'
    choices = [value for label, value in options
               if label == reply.lower() or not matched and (
                   NEVER.fullmatch(label) or label in ('never', 'never worked there', 'no, never worked there'))]
    value = None
    if field.type == 'boolean':
        value = reply
    elif len(choices) == 1:
        value = choices if field.type == 'multi_select' else choices[0]
    reason = ('Employer in your work history. Confirm the relationship.' if matched
              else 'No matching employer in your saved work history.')
    if value is None:
        reason += ' Choose the applicable option.'
    return Answer(value=value, source=source, reason=reason, evidence=evidence,
                  needs_review=bool(matched) or value is None)
