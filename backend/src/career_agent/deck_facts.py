"""Turn one missing answer into a scoped, reviewable profile observation."""
import hashlib
import re
from dataclasses import asdict
from functools import cache
from typing import Literal, NamedTuple

from pydantic import Field

from .application_judgment import normalize, question_category
from .applications import _write
from .apply_deck import (KIND, _card, app_id, can_write_drafts, missing, prepared_review_form,
                         review_profile, transition, web_fill_supported)
from .ats_schema import ApplicationForm, FormField
from .claim_checker import Step, check_document, sentence_texts
from .deck_answers import answer_memory, eligibility_country, remembered_choice, response_draft, review_question_ids
from .deck_choices import CHOICE_PROPOSAL
from .finder.profile import profile_summary
from .grounded_writing import grounded_run
from .models import StrictModel
from .posting_guard import clean_posting
from .profile_facts import _replace
from .question_families import canonical_response_key, classify
from .store import ident, now


class Paragraph(StrictModel):
    answer: str = Field(min_length=1, max_length=600, pattern=r'\S')


CONDENSE = Step('condense_answer', Paragraph,
    'Turn the candidate’s notes into a direct first-person answer to the question. Use one short '
    'paragraph of one to three sentences, or a single value for a short-answer question. Preserve '
    'uncertainty, units and scope. Use only the notes. Never assume a fact from the question.',
    None, 400, 'structured_writing', 'CAREER_COVER_MODEL')


class FactError(ValueError):
    pass


def condense(store, scope, card, field, notes):
    run_id = ident()
    source = dict(id='notes', key='interview.notes', value=notes, quote=notes)
    with grounded_run(store, scope, {**card['job'], 'id': card['id']}, hashlib.sha256(notes.encode()).hexdigest(),
                      run_id, result_type='answer_draft', summary='Condensed a dictated application answer') as call:
        result = CONDENSE.run(call, dict(question=clean_posting(field.label)[0],
                                         description=clean_posting(field.description)[0], notes=notes))
        text = ' '.join(result.answer.split())
        units = {i: dict(line=line, cited_ids=['notes'], allowed_ids=['notes'])
                 for i, line in enumerate(sentence_texts(text))}
        if len(units) > 3 or any(check['verdict'] != 'supported'
                                for check in check_document(call, units, {'notes': source}).values()):
            raise FactError('The draft could not be verified against your notes. Add a detail and try again.')
    return text, run_id


def examples(label, facts):
    """Offer whole résumé observations, never a generated guess or a truncated claim."""
    prompt = normalize(label)
    if not re.search(r'\b(describe|example|share|tell us|experience|project|built|accomplishments?)\b', prompt):
        return []
    if re.search(r'\b(how many|years? of|how long|recent|last \d+)\b', prompt):
        return []
    terms = set(re.findall(r'[a-z][a-z0-9+#]{1,}', prompt)) - set(
        'describe example share tell us your would could with this that have what about where when from '
        'they into were there which please experience working work worked specific time most how did you '
        've built build used using give one something on an the in or as to and of for it is by at my '
        'proud career accomplishments accomplishment project projects are'.split())
    broad = not terms and re.search(r'\b(accomplishments?|proud|projects?)\b', prompt)
    ranked = {}
    for fact in facts:
        if not fact['key'].endswith('.bullet') or not isinstance(fact['value'], str):
            continue
        text = ' '.join(fact['value'].split())
        if (not 15 <= len(text) <= 240 or '[redacted]' in text or clean_posting(text)[1]
                or re.match(r'^(?:this|that|it|these|they|those)\b', text, re.I)):
            continue
        words = set(re.findall(r'[a-z][a-z0-9+#]{1,}', normalize(text)))
        if broad or terms and terms <= words:
            ranked[text] = (not bool(re.search(r'\d', text)), len(text))
    return sorted(ranked, key=ranked.get)[:2]


class OpenField(NamedTuple):
    card: dict
    form: ApplicationForm
    field: FormField
    key: str
    options: list[str]
    drafts: list[str]


def open_fields(store, scope, finder_id=None, *, selected_ids=None):
    if finder_id is not None:
        selected_ids = [finder_id]
    cards = (store.all(scope, KIND) if selected_ids is None
             else [store.get(scope, KIND, app_id(i)) for i in selected_ids])

    @cache
    def candidate():
        return review_profile(store, scope)

    @cache
    def memories():
        return answer_memory(store, scope)

    @cache
    def facts():
        return profile_summary(store, scope)['facts']

    with store.db() as db:
        for card in cards:
            if not card or card['status'] not in ('needs_you', 'ready') or not card.get('form'):
                continue
            job = card['job']
            if (job.get('posting_flag') or not web_fill_supported(job, card['form'], card['answers'])
                    or not can_write_drafts(db, scope, card, include_offline=True)):
                continue
            form = prepared_review_form(card, job, candidate, memories)
            review = review_question_ids(card['form']['fields'], card['answers'])
            for field in form.fields:
                answer = card['answers'][field.id]
                if (field.id not in review or answer['source'] == 'job_answer'
                        or answer.get('value') and answer['source'] != CHOICE_PROPOSAL):
                    continue
                if (answer.get('memory') or {}).get('state') == 'declined':
                    continue
                key = canonical_response_key(field, job, country=eligibility_country(form, job),
                                             hint=memories().hint(field))
                if not key:
                    continue
                options, drafts = [], []
                if field.type in ('boolean', 'single_select'):
                    options = (['Yes', 'No'] if field.type == 'boolean' else
                               [o.label for o in field.options if o.label.strip() and remembered_choice(field, o.label)])
                    if not options:
                        continue
                elif field.type != 'number' and not (answer.get('memory') or {}).get('suggested_answer'):
                    drafts = examples(field.label, facts())
                yield OpenField(card, form, field, key, options, drafts)


def missing_facts(store, scope, finder_id=None):
    groups = {}
    for card, _, field, key, options, drafts in open_fields(store, scope, finder_id):
        answer = card['answers'][field.id]
        memory = answer.get('memory') or {}
        suggested = memory.get('suggested_answer')
        if suggested and options:
            suggested = next((opt for opt in options if remembered_choice(field, opt) == suggested), None)
        group = groups.setdefault(key, dict(
            suggested_answer=suggested, resolution=memory.get('state', 'ask'),
            reason=answer['reason'] if memory else None,
            required=field.required,
            finder_id=card['finder_id'], version=card['version'], field_id=field.id,
            label=clean_posting(field.label)[0], description=clean_posting(field.description)[0],
            drafts=drafts, options=options, can_dictate=not options,
            companies=[], count=0, occurrences=[]))
        if card['job']['company'] not in group['companies']:
            group['companies'].append(card['job']['company'])
        group['required'] |= field.required
        group['count'] += 1
        group['occurrences'].append(dict(finder_id=card['finder_id'], field_id=field.id))
    return sorted(groups.values(), key=lambda group: (not group['required'], -group['count'],
                                                       not group['can_dictate']))


MAX_CHOICES = 6


def _topic(label, options, description, state):
    # This groups presentation only. Each item keeps its original wording, choices and evidence key.
    if state != 'ask' or description or not {'Yes', 'No'} <= set(options) <= {'Yes', 'No', 'Not sure'}:
        return None
    q = normalize(label)
    if question_category(q) != 'qualification':
        return None
    if re.search(r'\b(?:currently employed|current employer)\b', q) and re.search(
            r'\b(?:clients?|partners?|competitors?|affiliates?)\b', q):
        return 'Which business relationships apply to your current employer?'
    if re.search(r'\b(?:experience|lead|interactions|worked|working|built|managed)\b', q):
        if re.search(r'\b(?:industry|industries|sector|fintech|healthcare|manufacturing|payments|retail|'
                     r'financial services|banking|education technology|hospitality|telecom|insurance)\b', q):
            return 'Which industries have you worked in?'
        if re.search(r'\b(?:customers?|clients?|sales engineering)\b', q):
            return 'What customer-facing work have you done?'
    if re.search(r'\b(?:years?|roles?|management|managing|leadership|leading|people|teams?|hiring)\b', q):
        return None
    if re.match(r'^(?:have you (?:ever )?used|do you have (?:any )?experience (?:using|with|working (?:with|on))) ', q):
        return 'Which tools and platforms have you used?'
    return None


def interview_questions(facts):
    """Bundle compatible choice controls into one prompt without merging their meanings."""
    groups = {}
    questions = []
    for fact in facts:
        topic = _topic(fact['label'], fact['options'], fact['description'], fact['resolution'])
        if not topic:
            questions.append(fact)
            continue
        key = topic, fact['required']
        if key not in groups or len(groups[key]['items']) == MAX_CHOICES:
            groups[key] = {**fact, 'label': topic, 'options': [], 'items': [], 'occurrences': [],
                           'companies': [], 'count': 0}
            questions.append(groups[key])
        group = groups[key]
        group['items'].append(fact)
        group['occurrences'].extend(fact['occurrences'])
        group['companies'] = list(dict.fromkeys(group['companies'] + fact['companies']))
        group['count'] += fact['count']
    result = [q['items'][0] if len(q.get('items', [])) == 1 else q for q in questions]
    if len(result) == len(facts):
        return facts
    return sorted(result, key=lambda q: (not q['required'], -len({o['finder_id'] for o in q['occurrences']})))


class Condensation(StrictModel):
    finder_id: int
    version: int
    field_id: str
    response_key: str
    quote: str
    text: str
    authority: Literal['model_generated'] = 'model_generated'


def save_fact(store, scope, finder_id, version, field_id, choice=None, raw_thoughts=None,
              confirmation_id=None, save_original=False):
    match = next((row for row in open_fields(store, scope, finder_id)
                  if row.field.id == field_id and row.card['version'] == version), None)
    if not match:
        raise FactError('This question changed. Reload your applications.')
    card, form, field, key, options, drafts = match
    if sum(value is not None for value in (choice, raw_thoughts, confirmation_id)) != 1:
        raise FactError('Choose one answer.')
    proposal = None
    run_id = confirmation_id
    if choice is not None:
        suggested = (card['answers'][field_id].get('memory') or {}).get('suggested_answer')
        if choice not in [*drafts, *options] and (options or not choice or choice != suggested):
            raise FactError('Pick one of the offered answers.')
        text = quote = choice
    elif confirmation_id:
        row = store.get(scope, 'answer_condensation', confirmation_id)
        if not row or (row['finder_id'], row['version'], row['field_id'], row['response_key']) != (
                finder_id, version, field_id, key):
            raise FactError('This draft changed. Review the question again.')
        text, quote = row['text'], row['quote']
    else:
        quote = (raw_thoughts or '').strip()
        if options or not quote:
            raise FactError('Choose an answer or add your thoughts.')
        text = quote
        if field.type == 'number':
            if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', quote):
                raise FactError('Enter a number.')
        elif not save_original:
            try:
                text, run_id = condense(store, scope, card, field, quote)
            except FactError:
                raise
            except Exception as exc:
                raise FactError('Could not draft and check this answer. Save your original notes or retry.') from exc
            proposal = Condensation(finder_id=finder_id, version=version, field_id=field_id,
                                    response_key=key, quote=quote, text=text)
    if run_id:
        card['answer_draft_run_id'] = run_id
        card['cost_usd'] = card.get('cost_usd', 0) + store.run_cost(scope, run_id)['estimated_usd']
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        _validate_current(db, scope, match)
        if proposal:
            _write(db, scope, 'answer_condensation', run_id, proposal.model_dump(), now())
            # Only whitespace, an initial filler and a final period can change without approval.
            spoken = re.sub(r'^(?:um|uh), +', '', ' '.join(quote.split()), flags=re.I)
            if text not in (spoken, spoken + '.'):
                return {'suggested_answer': text, 'confirmation_id': run_id}
        _record_response(db, scope, match, text, quote)
        _update_card(db, scope, card, form)
    return {'answer': text}


def _validate_current(db, scope, match):
    card, _, field, key, _, _ = match
    finder_id, version, field_id = card['finder_id'], card['version'], field.id
    current = _card(db, scope, finder_id)
    if current['version'] != version or not can_write_drafts(db, scope, current, include_offline=True):
        raise FactError('This card changed. Reload your applications.')
    active = {r[0] for r in db.execute("SELECT id FROM profile_facts WHERE scope=? AND key=? AND status='active'",
                                       (scope, key))}
    prior = card['answers'][field_id].get('memory') or {}
    if active and (prior.get('state') != 'confirm' or active != set(prior['evidence_ids'])):
        raise FactError('You’ve already answered this question. Reload your applications.')


def _record_response(db, scope, match, text, quote):
    card, form, field, key, _, _ = match
    fact = _replace(db, scope, dict(category='application', key=key, value=text, quote=quote,
                                   source_kind='interview', source_ref=field.label, confidence=1.0), now())
    from .family_fallback import cached_family
    spec = classify(field, card['job'], country=eligibility_country(form, card['job']),
                    hint=cached_family(db, scope, field))
    _write(db, scope, 'response_context', fact['id'], asdict(spec), now())
    card['answers'][field.id] = response_draft(field, fact).model_dump()


def _update_card(db, scope, card, form):
    blanks = missing(form, card['answers'])
    transition(db, scope, card, 'needs_you' if blanks else 'ready', missing=blanks)


def save_choices(store, scope, answers):
    """Save explicit Interview choices together or reject the whole stale request."""
    requested = {(a['finder_id'], a['version'], a['field_id']): a['choice'] for a in answers}
    if not requested or len(requested) != len(answers) or len(requested) > MAX_CHOICES:
        raise FactError('Select an answer once per item.')
    selected = {}
    topic = None
    cards = {}
    selected_ids = sorted({a['finder_id'] for a in answers})
    for row in open_fields(store, scope, selected_ids=selected_ids):
        card, form, field, key, options, _ = row
        identity = card['finder_id'], card['version'], field.id
        if identity not in requested:
            continue
        choice = requested[identity]
        state = (card['answers'][field.id].get('memory') or {}).get('state', 'ask')
        group = _topic(field.label, options, field.description, state)
        if (not group or topic and topic != group or choice not in options or key in selected):
            raise FactError('Choose an offered answer once for each item in this question.')
        topic = group
        selected[key] = row, choice
        cards[card['finder_id']] = card, form
    if len(selected) != len(requested):
        raise FactError('A question changed. Reload your applications.')
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        for row, choice in selected.values():
            _validate_current(db, scope, row)
            _record_response(db, scope, row, choice, choice)
        for card, form in cards.values():
            _update_card(db, scope, card, form)
    return {'saved': len(selected)}
