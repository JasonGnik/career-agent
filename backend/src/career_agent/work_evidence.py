"""Ground employment and experience answers in candidate-authored facts."""

import re

from .application_judgment import normalize
from .profile_projection import usable
from .question_families import experience


def work_facts(rows):
    facts = []
    for row in rows:
        key = row['key']
        if not key.startswith(('skills.', 'stories.', 'skill_evidence.', 'experience.')):
            continue
        if row['source_kind'] not in ('user_edit', 'interview', 'resume', 'linkedin', 'apply_profile'):
            continue
        if usable(row) or key.endswith('.company') and row['status'] != 'superseded':
            facts.append(row)
    return facts


_PARTIAL = re.compile(
    r'\b(?:(?:partial|incomplete|abridged|selected|recent|representative|limited|condensed|sample) '
    r'(?:(?:employment|professional|work|career|job) )?(?:history|experience|roles|positions|jobs|employers)'
    r'|(?:earlier|additional|other|some|prior|previous) (?:roles|positions|experience|jobs|employers|employment)'
    r' (?:are |were |have been )?(?:omitted|excluded|not (?:shown|listed|included)|available (?:on|upon) request)'
    r'|(?:not (?:a |an )?(?:full|complete|exhaustive)|non-exhaustive) (?:list|record|history)'
    r'|(?:employment|work|career) history (?:is )?(?:incomplete|partial|abridged|limited))\b', re.I)


def partial_history(store, scope, facts):
    """Check the documents behind the ledger, including pre-migration uploads."""
    sources = {(row['source_kind'], row['source_ref']) for row in facts
               if row['source_kind'] in ('resume', 'linkedin') and row['key'].startswith('experience.')}
    for kind, ref in sources:
        doc = store.get(scope, 'document' if kind == 'resume' else 'profile_document', ref)
        if doc and (doc.get('truncated') or _PARTIAL.search(normalize(doc.get('text') or ''))):
            return True
    return False


def dated_history(employers, evidence):
    dates = {row['key']: row['value'] for row in evidence.get('work_history', [])
             if row['key'].endswith(('.start', '.end'))}
    for employer in employers:
        prefix = employer['key'].removesuffix('company')
        start = re.search(r'\b(?:19|20)\d{2}\b', dates.get(prefix + 'start', ''))
        end = dates.get(prefix + 'end', '')
        if not start:
            return False
        if end.casefold() in ('current', 'present', 'now'):
            continue
        finish = re.search(r'\b(?:19|20)\d{2}\b', end)
        if not finish or finish[0] < start[0]:
            return False
    return True


def company_key(company):
    # Only legal suffixes are interchangeable. "Acme Labs" is distinct from "Acme".
    name = normalize(company).rstrip('., ')
    return re.sub(r',? (?:inc|incorporated|llc|corp|corporation|ltd|limited|plc)$', '', name).strip()


def names(company):
    key = company_key(company)
    if match := re.fullmatch(r'(.+?) \((?:formerly |fka |dba |also known as )?([^()]+)\)', key):
        return {company_key(match[1]), company_key(match[2])}
    return {key}


def previous_targets(question, company):
    """Bind the named subject to the posting before considering absence evidence."""
    match = re.fullmatch(
        r'(?:(?:have you (?:ever )?(?:previously )?(?:been (?:previously )?employed|worked)|'
        r'(?:are|were) you an? (?:former|previous|current or (?:previous|former)) (?:employee|worker))'
        r' (?:by|at|for|of) (.+?)|are you a (?:current or )?(?:previous|former) (.+?) employee)',
        question.removesuffix(' before'))
    if not match:
        return set()
    target = match[1] or match[2]
    agency = re.search(r'[,;]? or (?:by |through )?an agency representing (.+)$', target)
    if agency:
        if company_key(agency[1]) != company_key(company):
            return set()
        target = target[:agency.start()]
    target = re.sub(r'[,;]? (?:and/)?or (?:any of )?(?:its |our )?(?:entities|affiliates|subsidiaries|agencies)$', '', target)
    if not names(company).intersection(names(target)):
        return set()
    if '(' in target and not re.search(r'\((?:formerly |fka |dba |also known as )', target):
        return set()
    return names(company) | names(target)


def current_relationship(target, company, current, evidence):
    # A named relationship can come from the question or an explicit, present
    # statement by the candidate. A different company name alone proves nothing.
    employer = names(current[0]['value'])
    if company_key(target) == company_key(company):
        return bool(names(company) & employer), current, 'Current employer in your profile.'
    relation = r'(?:client|partner|competitor|affiliate)'
    if named := re.fullmatch(rf'(.+?),? an? {relation} of (.+)', target):
        if company_key(named[2]) == company_key(company) and names(named[1]) & employer:
            return True, current, 'Current employer explicitly named in the question.'
    group = re.fullmatch(rf'an? ({relation}(?:, {relation})*(?:,? or {relation})?) of (.+)', target)
    if not group or company_key(group[2]) != company_key(company):
        return None
    for row in evidence.get('work_facts', []):
        if row['source_kind'] not in ('user_edit', 'interview') or not usable(row):
            continue
        claim = re.fullmatch(rf'(.+?) is an? ({relation}) of (.+)', support_text(row).rstrip('.'))
        if claim and claim[2] in group[1] and company_key(claim[3]) == company_key(company) and names(claim[1]) & employer:
            return True, [*current, row], 'Your current employer and the stated relationship match.'
    return None


def employment_answer(question, company, previous, cfg, evidence):
    if not company or not company_key(company) or len(question) > 500:
        return None
    current = evidence.get('profile.current_company', [])
    if question.startswith('are you currently employed by '):
        if not current or not isinstance(current[0]['value'], str):
            return None
        target = question.removeprefix('are you currently employed by ')
        return current_relationship(target, company, current, evidence)

    targets = names(company) if previous else previous_targets(question, company)
    if not targets:
        return None
    employers = [row for row in evidence.get('work_facts', [])
                 if row['key'].startswith('experience.') and row['key'].endswith('.company')]
    if any(not usable(row) for row in employers):
        return None
    listed = getattr(cfg, 'previous_employers', ())
    companies = [row for row in employers if isinstance(row['value'], str) and row['value'].strip()]
    companies.extend({'source_kind': 'apply_profile', 'source_ref': 'previous_employers', 'quote': name,
                      'value': name} for name in listed if name.strip())
    if current and isinstance(current[0]['value'], str) and current[0] not in companies:
        companies.append(current[0])
    matches = [row for row in companies if names(row['value']) & targets]
    if matches:
        if not re.search(r'\bever\b|\bcurrent or\b', question):
            matches = [row for row in matches if row not in current]
            if not matches:  # A current role alone cannot establish former employment.
                return None
        return True, [matches[0]], 'Employer listed in your work history.'
    if evidence.get('partial_history') or not dated_history(employers, evidence):
        return None
    if not employers and (not listed or cfg.use_example_answers):
        return None
    if any(row not in current for row in companies):
        return False, companies, 'No matching employer found in the listed work history. Verify any aliases or agency work.'
    return None


_TERMS = (
    ('aws', 'amazon web services'), ('gcp', 'google cloud platform'), ('azure', 'microsoft azure'),
    ('sentry',), ('fintech', 'financial technology'), ('payments',), ('crypto', 'cryptocurrency'),
    ('stablecoin', 'stablecoins'), ('blockchain',), ('idp', 'identity provider'),
    ('hris', 'human resources information system'), ('erp', 'enterprise resource planning'),
    ('poc', 'pocs', 'proof of concept', 'proofs of concept'),
    ('pov', 'povs', 'proof of value', 'proofs of value'),
    ('sales engineering', 'sales engineer'), ('solutions engineering', 'solutions engineer'),
    ('ai agents', 'ai agent'), ('production ai agents',),
)
_ALIASES = {term: group for group in _TERMS for term in group}


def experience_terms(question):
    # Parse only a single experience predicate or an explicit disjunction. A
    # conjunctive list, role qualifier, minimum or rating can't be reduced to one skill.
    if match := re.fullmatch(
            r'do you have (?:experience (?:with|in|within|working on|as an?) (.+?)|(.+?) experience)', question):
        topic = match[1] or match[2]
    elif parsed := experience(question):
        family, slots = parsed
        if family != 'experience.skill':
            return ()
        topic = slots['skill']
    else:
        return ()
    if topic.endswith(' solutions') and re.search(r'\b(?:hris|idp|erp)\b', topic):
        topic = topic.removesuffix(' solutions')
    items = re.split(r',? (?:and/)?or |, ', topic) if ' or ' in topic or ' and/or ' in topic else [topic]
    if len(items) > 12 or any(item not in _ALIASES and not re.fullmatch(r'[a-z][\w+#.-]{1,40}', item) for item in items):
        return ()
    return tuple(alias for item in items for alias in _ALIASES.get(item, (item,)))


def support_text(row):
    value = row['value']
    if isinstance(value, dict):
        value = value.get('action') or value.get('description') or value.get('narrative')
    return normalize(value) if isinstance(value, str) else ''


# Match the action the candidate took, not a term anywhere in their resume.
# Each additional qualifier has to be attested in that same statement.
_AGENT_WORK = re.compile(r'(?:do you have (?:hands-on )?experience building and deploying|have you built and deployed) '
                         r'ai agents for (?:customers|clients) in production(?: environments)?')
_EVALUATIONS = re.compile(r'do you (?:actively )?lead (povs or pocs|pocs or povs|povs|pocs) for customer evaluations')
_ROLE = re.compile(r'do you have experience as a (sales solutions?|solutions?|sales) engineer '
                   r'in a customer[- ]facing role at a technology company')
_NEGATIVE = re.compile(r"\b(?:no|not|never|without|lack|unable|didn't|haven't|learning|plan|planned|would|could|"
                       r"instead of|replaced|rather than|alternative to|except|simulat\w*|mock\w*)\b")
_ACTION = (r'^(?:i )?(?:used?|worked (?:in|on|with|as an?)|implemented|integrated|deployed|built|developed|'
           r'designed|configured|led|created) ')
_TOOL = r'(?:[\w -]{1,60} (?:using|with|via|on|in|to) )?'


def experience_support(question, evidence):
    if len(question) > 300:
        return None
    terms = experience_terms(question)
    agents = _AGENT_WORK.fullmatch(question)
    evaluations = _EVALUATIONS.fullmatch(question)
    role = _ROLE.fullmatch(question)
    if not (terms or agents or evaluations or role):
        return None
    for row in evidence.get('work_facts', []):
        key = row['key']
        if not ('.bullet.' in key or key.endswith('.title') or key.startswith(('skills.', 'stories.', 'skill_evidence.'))):
            continue
        text = support_text(row)
        if not text or _NEGATIVE.search(text):
            continue
        if key.startswith('skills.') or key.endswith('.title'):
            if text in terms:
                return row
            continue
        for sentence in re.split(r'[.!?;] ', text):
            if agents and re.match(r'^(?:i )?built and deployed (?:production )?ai agents\b', sentence):
                if re.search(r'\bproduction\b', sentence) and re.search(r'\b(?:customers?|clients?)\b', sentence):
                    return row
            if role and re.match(rf'^(?:i )?(?:worked as|was|am) a customer[- ]facing {role[1]} engineer '
                                 r'at a technology company\b', sentence):
                return row
            if evaluations and re.match(r'^(?:i )?(?:actively )?lead (povs|pocs) for customer evaluations\b', sentence):
                if any(term in sentence for term in evaluations[1].split(' or ')):
                    return row
            if any(re.match(_ACTION + _TOOL + re.escape(term) + r'(?=\s|[.,:]|$)', sentence) for term in terms):
                return row
    return None
