"""Rank required questions, then commit only the candidate's explicit answers."""
import hashlib
import json
import re
from collections import defaultdict
from html import unescape

from .answer_facts import FACT_PREFIX
from .application_judgment import normalize
from .apply_deck import _card, can_write_drafts, decide, missing, transition
from .company_intake import is_company_prompt
from .deck_answers import eligibility_country, remembered_choice, response_draft, response_storage_key
from .deck_age import BIRTH_KEY, BIRTH_QUESTION, age_answer
from .deck_choices import sensitive_question
from .deck_facts import FactError, open_fields
from .intake_claims import QUALIFICATION_PREFIX, LINKEDIN_KEY, OFFICE_KEY, OFFICE_QUESTION, OFFICE_REVIEW, answer_format, history_slot, shared_key, valid_value
from .posting_guard import clean_posting
from .profile_facts import _replace
from .store import now


def repeated_confirmations(rows):
    """Personal choices apply only to the displayed jobs, never to future openings."""
    groups = defaultdict(list)
    for row in rows:
        f, job = row.field, row.card['job']
        text, flagged = clean_posting(f.label + ' ' + f.description)
        if (flagged or not text or is_company_prompt(f, job['company']) or not job['company']
                or re.search(r'\b(?:this application|answers above|my answers|information (?:provided|submitted)|'
                             r'signature|under penalty|if (?:yes|no)|previous question|above|below)\b', text, re.I)):
            continue
        if re.search(r'\b(?:arbitrat\w*|certif(?:y|ication)|information i have provided)\b', text, re.I):
            continue
        if not f.description and (len(row.options) == 1 or re.search(
                r'\b(?:policy|notice|disclosure|acknowledg\w*)\b|\bconsent$', text, re.I)):
            continue
        country = eligibility_country(row.form, job)
        if not country and re.search(r'country|region|location|sponsor|authori[sz]|eligib', text, re.I):
            continue
        identity = (job['company'], country, f.section, f.label, f.description, f.type, tuple(row.options))
        groups[identity].append(row)
    for identity, group in groups.items():
        if len(group) < 2 or len({r.card['finder_id'] for r in group}) != len(group):
            continue
        question = summarize(group, ('confirm', identity))
        question.update(confirm=True, jobs=[
            f"{r.card['job']['title']} · {r.card['job'].get('location') or identity[1] or ''} (#{r.card['finder_id']})"
            for r in group])
        yield question, group


def confirm_jobs(store, scope, token, value):
    candidates = []
    ids = {int(i) for i in token.split(':')[1].split(',')}
    list(open_fields(store, scope, finder_ids=ids, confirmations=candidates))
    for question, group in repeated_confirmations(candidates):
        if question['token'] != token or value not in question['options']:
            continue
        count = 0
        for row in group:
            field_id = row.field.id
            choice = remembered_choice(row.field, value)
            if not choice:
                raise FactError('Choose an offered answer.')
            try:
                decide(store, scope, row.card['finder_id'], action='save', version=row.card['version'],
                       edits={field_id: choice}, confirmed_fields=[field_id])
            except ValueError:
                continue
            count += 1
        if count:
            message = f'Confirmed for {count} of {len(group)} jobs.'
            if count != len(group):
                message += ' Reload to review the remaining jobs.'
            return dict(fields=count, cards=count, groups=1, answer=message)
    raise FactError('The jobs or choices changed. Reload the interview.')


def claims(rows):
    groups = defaultdict(list)
    for row in rows:
        job = row.card['job']
        if not is_company_prompt(row.field, job['company']) and not re.search(
                r'\b(?:random number|captcha|attention check|prove you are human)\b', row.field.label, re.I):
            key = BIRTH_KEY if row.key == BIRTH_KEY else shared_key(row.field, job, row.key)
            groups[key].append(row)
    return {key: group for key, group in groups.items() if any(r.field.required for r in group)}


def token(key, group):
    targets = sorted((r.card['finder_id'], r.card['job']['company'], r.card['job']['title'],
                      r.card['job'].get('location') or '', r.card['job'].get('url') or '', r.field.model_dump_json()) for r in group)
    digest = hashlib.sha256(json.dumps([key, targets]).encode()).hexdigest()
    return digest + ':' + ','.join(str(i) for i in sorted({t[0] for t in targets}))


def topic(row):
    f = row.field
    q = f.label.lower()
    if slot := history_slot(f):
        return f'What were the details of job {int(slot[2]) + 1}, starting with your most recent?'
    if re.fullmatch(r'(?:start|end) date (?:year|month)', q):
        return None
    if re.search(r'\b(?:sat|act|gre|gpa)\b', q):
        return 'Which grades and test scores can you share?'
    if re.search(r'\b(?:interviewed|worked (?:at|for|with)|employed (?:at|by)|employment history|former employee|current employee)\b', q):
        return 'Which employers have you worked with or interviewed with?'
    if re.search(r'\b(?:travel|shift|weekends?|nights?)\b', q):
        return 'What travel and shifts would work for you?'
    if re.search(r'\b(?:on[- ]?site|in[- ]person|hybrid|office|relocate)\b', q):
        return 'Where and how often can you work in person?'
    if re.search(r'\b(?:preferred name|currently reside|current country|located|legal address|contact preference)\b', q):
        return 'What name, location and contact details should we use?'
    if re.search(r'\b(?:start date|available to start|notice period|able to join)\b', q):
        return 'When could you start?'
    if re.search(r'\byears? (?:of |with |in |using )', q) and 'experience' in q:
        return 'How much experience do you have with each skill?'
    return None


def summarize(group, key):
    required = [r for r in group if r.field.required]
    row = required[0]
    card, _, field, _, options, drafts = row
    context = field.section
    if context == 'Employment':
        for previous in row.form.fields:
            if previous.id == field.id:
                break
            if re.fullmatch(r'Company \d+', previous.label):
                context = previous.label
    if re.fullmatch(r'(start|end)-(month|year)--\d+', field.name):
        context = 'Education'
    links = re.findall(r"""<a\s+[^>]*?\bhref=["'](https://[^"'<>\s]+)["']""", field.description, re.I)
    result = dict(token=token(key, group), links=[unescape(link) for link in links], required=True, finder_id=card['finder_id'],
                field_id=field.id, context=context, version=card['version'], title=card['job']['title'],
                label=clean_posting(field.label)[0], description=clean_posting(field.description)[0],
                options=[v.strip() for v in options], drafts=drafts, can_draft=not options, format=answer_format(field),
                confirm=sensitive_question(field) or bool(re.search(r'policy|attest|certify|confirm', field.label, re.I)),
                count=len(group), required_count=len(required), cards=len({r.card['finder_id'] for r in required}),
                companies=sorted({r.card['job']['company'] for r in group}),
                occurrences=[dict(finder_id=r.card['finder_id'], field_id=r.field.id) for r in group])

    if field.type == 'multi_select':
        result.update(format='multiple', confirm=True)
    if key == BIRTH_KEY:
        result.update(label=BIRTH_QUESTION, context='', links=[], options=[], drafts=[], format='date',
                      description='Save this privately to answer age limits. Employers see only Yes or No.',
                      can_draft=False, required=False)
    if key == LINKEDIN_KEY:
        result.update(label='What LinkedIn profile URL should applications use?', description='', context='Contact details',
                      links=[], drafts=[], can_draft=False)
    if key == OFFICE_KEY:
        result.update(label=OFFICE_QUESTION, description='', context='Work preferences', links=[],
                      options=['Yes', OFFICE_REVIEW], drafts=[], format='choice', can_draft=False)
    return result


def individual_question(group):
    if len(group) > 1 or group[0].key.startswith(QUALIFICATION_PREFIX):
        return False
    field = group[0].field
    return not (history_slot(field) or answer_format(field) == 'years' or field.section in ('Education', 'Employment', 'Experience')
                or re.search(r'\b(?:education|university|college|degree|academic|major|graduate|gpa|sat|act|gre|'
                             r'employ\w*|interview\w*|worked|contractor|eligible|eligibility|sponsor\w*|'
                             r'citizen\w*|visa|legal\w*|authori[sz]\w*|policy|privacy|clearance|'
                             r'phone|e-?mail|name|address|start date|notice period|reside|residence)\b',
                             field.label, re.I))


def ranked(rows):
    buckets = defaultdict(list)
    blockers = {}
    for key, group in claims(rows).items():
        for r in group:
            fid = r.card['finder_id']
            if fid not in blockers:
                blockers[fid] = missing(r.form, r.card['answers'])
        heading = None if key in (OFFICE_KEY, BIRTH_KEY) else topic(group[0])
        buckets[heading, key not in (OFFICE_KEY, BIRTH_KEY) and individual_question(group)].append((key, group))

    def priority(item, answers=1):
        key, group = item
        ids = defaultdict(set)
        for r in group:
            if r.field.required:
                ids[r.card['finder_id']].add(r.field.id)
        finishes = sum(all(fields.intersection(g) for g in blockers[fid]) for fid, fields in ids.items())
        fields = sum(map(len, ids.values()))
        return (-(fields + len(ids) + 2 * finishes) / answers, -fields, key)

    questions = []
    for (heading, individual), items in buckets.items():
        items.sort(key=priority)
        if history_slot(items[0][1][0].field):
            order = ['company-name', 'title', 'start-date-month', 'start-date-year', 'end-date-month', 'end-date-year', 'duties', 'responsibilities']
            items.sort(key=lambda item: order.index(history_slot(item[1][0].field)[1]))
        size = 1
        if heading:
            size = 6 if history_slot(items[0][1][0].field) or heading.startswith('Which grades') else 3
        for start in range(0, len(items), size):
            batch = items[start:start + size]
            members = [r for _, group in batch for r in group]
            parts = [summarize(group, key) for key, group in batch]
            if len(parts) == 1:
                question = parts[0]
            else:
                question = summarize(members, heading)
                question.update(label=heading, description='', links=[], parts=parts, options=[], drafts=[], can_draft=False,
                                confirm=any(p['confirm'] for p in parts))
            if individual:
                question['job_specific'] = True
            questions.append((priority((batch[0][0], members), len(parts)), question))
    return [q for _, q in sorted(questions, key=lambda pair: pair[0])]


def save_entries(store, scope, entries, *, rows=None):
    if rows is None:
        try:
            ids = {int(i) for entry in entries for i in entry['token'].split(':')[1].split(',')}
        except (IndexError, ValueError):
            raise FactError('Invalid question. Reload the interview.') from None
        rows = open_fields(store, scope, finder_ids=ids)
    available = {token(key, group): (key, group) for key, group in claims(rows).items()}
    reply = entries[0]['value'] if len(entries) == 1 else f'{len(entries)} answers saved.'
    cards = {}
    required_cards = set()
    fields = 0
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        for entry in entries:
            match = available.pop(entry['token'], None)
            if not match:
                raise FactError('This question changed. Reload the interview.')
            key, group = match
            value = entry['value'].strip()
            storage = {response_storage_key(row.field, row.card['job'], key, value, value) for row in group}
            if len(storage) != 1 or None in storage:
                raise FactError('Save this company-specific answer on its application card.')
            key, = storage
            if db.execute("SELECT 1 FROM profile_facts WHERE scope=? AND key=? AND status IN ('active','conflict')",
                          (scope, key)).fetchone():
                raise FactError('Review the existing answer in your profile.')
            if key == OFFICE_KEY and value not in ('Yes', OFFICE_REVIEW):
                raise FactError('Choose a work preference.')
            prompt = OFFICE_QUESTION if key == OFFICE_KEY else group[0].field.label
            if key == BIRTH_KEY:
                prompt = BIRTH_QUESTION
                if len(entries) == 1:
                    reply = 'Date of birth saved.'
            if key.startswith(FACT_PREFIX):
                first = group[0]
                prompt = f"finder-{first.card['finder_id']}/{first.field.id}"
            fact = _replace(db, scope, dict(category=key.split('.', 1)[0], key=key, value=value, quote=value,
                                           source_kind='interview', source_ref=prompt,
                                           confidence=1.0), now())
            if key == OFFICE_KEY and value == OFFICE_REVIEW:
                continue
            for row in group:
                if key == BIRTH_KEY:
                    draft = age_answer(row.field, value)
                    if not draft:
                        raise FactError('Enter a valid date of birth in the past.')
                else:
                    values = value.splitlines() if row.field.type == 'multi_select' else [value]
                    selected = {normalize(v) for v in values}
                    if (not valid_value(row.field, value) or len(selected) != len(values)
                            or row.options and not selected <= {normalize(o) for o in row.options}):
                        raise FactError('Check the format or select an offered answer.')
                    draft = response_draft(row.field, fact)
                if not draft:
                    raise FactError('This answer does not match the form.')
                row.card['answers'][row.field.id] = draft.model_dump()
                cards[row.card['finder_id']] = row
                if row.field.required:
                    fields += 1
                    required_cards.add(row.card['finder_id'])
        for fid, row in cards.items():
            current = _card(db, scope, fid)
            if not can_write_drafts(db, scope, current, include_offline=True) or current['version'] != row.card['version']:
                raise FactError('This job changed. Reload the interview.')
            blanks = missing(row.form, row.card['answers'])
            transition(db, scope, row.card, 'needs_you' if blanks else 'ready', missing=blanks)
    return dict(answer=reply, fields=fields, cards=len(required_cards), groups=len(entries))
