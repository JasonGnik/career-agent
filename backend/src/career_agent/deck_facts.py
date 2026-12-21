"""Turn one missing answer into a scoped, reviewable profile observation."""
import hashlib
import re
from functools import cache
from typing import NamedTuple

from pydantic import Field

from .answer_facts import FACT_PREFIX, fact_key
from .application_judgment import normalize
from .apply_deck import (KIND, _card, app_id, can_write_drafts, decide, missing, prepared_review_form,
                         review_profile, transition, web_fill_supported)
from .ats_schema import ApplicationForm, FormField
from .claim_checker import Step, check_document, sentence_texts
from .company_intake import is_company_prompt
from .intake_claims import LINKEDIN_KEY, intake_key, normalize_edit, shared_key, valid_value
from .deck_answers import (answer_memory, eligibility_country, memory_key, model_question, qualification_key, remembered_choice, requisition_key,
                           response_draft, response_key, response_storage_key, review_question_ids, scoped_response_key)
from .deck_age import BIRTH_KEY, age_requirement
from .deck_choices import CHOICE_PROPOSAL, needs_confirmation
from .finder.profile import interview_voice, profile_summary
from .grounded_writing import grounded_run
from .models import StrictModel
from .posting_guard import clean_posting
from .profile_facts import _replace, profile_facts
from .store import ident, now
from .submitted_voice import keywords, voice_examples


class Paragraph(StrictModel):
    answer: str = Field(min_length=1, max_length=600, pattern=r'\S')


CONDENSE = Step('condense_answer', Paragraph,
    'Turn the candidate’s notes into a direct first-person answer to the question. Use one short '
    'paragraph of one to three sentences, or a single value for a short-answer question. Preserve '
    'uncertainty, units and scope. Keep the main point of the notes. Use only the notes and, when supplied, '
    'directly relevant profile facts. Never assume a fact from the question. Use voice_sample and voice_examples '
    'only to match tone, rhythm and directness. Never copy their placeholders or use them as evidence.',
    None, 400, 'structured_writing', 'CAREER_COVER_MODEL')


class FactError(ValueError):
    pass


def condense(store, scope, card, field, notes, *, polish=False):
    run_id = ident()
    sources = {'notes': dict(id='notes', key='interview.notes', value=notes, quote=notes)}
    context = dict(question=clean_posting(field.label)[0], description=clean_posting(field.description)[0], notes=notes)
    if polish:
        terms = keywords(field.label + ' ' + notes)
        facts = profile_summary(store, scope, interview_examples=True)['facts']
        facts.sort(key=lambda f: len(terms & keywords(f['quote'])), reverse=True)
        context.update(facts=facts[:8], voice_sample=interview_voice(store, scope),
                       voice_examples=voice_examples(store, scope, [field], card['job']['company']).get(field.id, []))
        sources.update((f['id'], f) for f in context['facts'])
    with grounded_run(store, scope, {**card['job'], 'id': card['id']}, hashlib.sha256(notes.encode()).hexdigest(),
                      run_id, result_type='answer_draft', summary='Condensed a dictated application answer') as call:
        result = CONDENSE.run(call, context)
        text = ' '.join(result.answer.split())
        units = {i: dict(line=line, cited_ids=list(sources), allowed_ids=list(sources))
                 for i, line in enumerate(sentence_texts(text))}
        checks = check_document(call, units, sources).values() if len(units) <= 3 else []
        if (not any('notes' in claim['fact_ids'] for check in checks for claim in check['claims'])
                or any(check['verdict'] != 'supported' for check in checks)):
            raise FactError('The draft could not be verified against your notes. Add a detail and try again.')
    return text, run_id


def draft_from_notes(store, scope, finder_id, version, field_id, notes):
    def editable_card():
        card = store.get(scope, KIND, app_id(finder_id))
        with store.db() as db:
            if (not can_write_drafts(db, scope, card, include_offline=True) or card['version'] != version
                    or card['status'] not in ('needs_you', 'ready', 'awaiting_answer')):
                raise FactError('This card changed. Reload your applications.')
        return card

    card = editable_card()
    form = prepared_review_form(card, card['job'], lambda: review_profile(store, scope), lambda: answer_memory(store, scope))
    field = next((f for f in form.fields if f.id == field_id), None)
    if (not field or not model_question(field, card['job'], {}, from_notes=True)
            or field_id not in review_question_ids(card['form']['fields'], card['answers'])):
        raise FactError('Drafting is unavailable for this question.')
    try:
        text, _ = condense(store, scope, card, field, notes.strip(), polish=True)
    except FactError:
        raise
    except Exception as exc:
        raise FactError('Could not draft and check this answer. Check your provider in Settings and retry.') from exc
    editable_card()
    return {'answer': text}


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


def open_fields(store, scope, finder_id=None, *, finder_ids=None, confirmations=None):
    if finder_id is not None:
        finder_ids = {finder_id}
    cards = (store.all(scope, KIND) if finder_ids is None else
             (store.get(scope, KIND, app_id(fid)) for fid in sorted(finder_ids)))

    @cache
    def candidate():
        return review_profile(store, scope)

    @cache
    def memories():
        return answer_memory(store, scope)

    @cache
    def facts():
        return profile_summary(store, scope)['facts']

    @cache
    def known_answers():
        saved = [f for f in profile_facts(store, scope) if (f['key'] == LINKEDIN_KEY and f['status'] in ('active', 'conflict', 'declined'))
                 or (f['key'].startswith(('application.response.', FACT_PREFIX))
                     and f['status'] in ('active', 'conflict'))]
        labels = {normalize(row['question']).rstrip('?.: ') for row in memories().values()}
        labels.update(normalize(f['source_ref']).rstrip('?.: ') for f in saved if f['source_kind'] == 'interview')
        return {f['key'] for f in saved}, labels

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
            country = eligibility_country(form, job)
            for field in form.fields:
                answer = card['answers'][field.id]
                if (field.id not in review or answer['source'] == 'job_answer'
                        or answer.get('value') and answer['source'] not in (CHOICE_PROPOSAL, 'experience draft')):
                    continue
                if finder_id is None and age_requirement(field):
                    yield OpenField(card, form, field, BIRTH_KEY, [], [])
                    continue
                shared = qualification_key(field, job) if finder_id is None else None
                key = shared or response_key(field, job)
                if field.type == 'multi_select' and finder_id is not None:
                    continue
                if answer['source'] == 'experience draft' and not shared:
                    continue
                if key == LINKEDIN_KEY and key in known_answers()[0]:
                    continue
                personal = (confirmations is not None and not key and field.required
                            and field.type in ('boolean', 'single_select') and not field.alternative_group
                            and not field.file_upload and form.ats != 'workday' and needs_confirmation(field, answer))
                if not key and not personal:
                    continue
                if finder_id is None:
                    # An incompatible menu or job-specific context needs card review.
                    # Never promote an answer to a broader scope to make it fit.
                    saved, labels = known_answers()
                    identity = memory_key(field, job['company'], requisition_key(job), country=country)
                    intake = intake_key(field, job, key)
                    label = normalize(field.label).rstrip('?.: ')
                    if (answer['source'] == 'answer memory' or identity in memories()
                            or answer['source'] == 'profile.previous_employers' and not shared
                            or shared_key(field, job, key) in saved or intake in saved or key in saved
                            or fact_key(field, job, intake) in saved or scoped_response_key(field, job, intake) in saved
                            or (field.type in ('boolean', 'single_select') and label in labels
                                and not re.search(r'\binterviewed\b', label))):
                        continue
                options, drafts = [], []
                if field.type in ('boolean', 'single_select', 'multi_select'):
                    options = (['Yes', 'No'] if field.type == 'boolean' else
                               [o.label for o in field.options if o.label.strip() and remembered_choice(field, o.label)])
                    if not options:
                        continue
                elif key != LINKEDIN_KEY:
                    drafts = examples(field.label, facts())
                row = OpenField(card, form, field, key, options, drafts)
                if personal:
                    confirmations.append(row)
                else:
                    yield row


def missing_facts(store, scope, finder_id=None):
    groups = {}
    for card, _, field, key, options, drafts in open_fields(store, scope, finder_id):
        if is_company_prompt(field, card['job']['company']):
            continue
        group = groups.setdefault(intake_key(field, card['job'], key), dict(
            required=field.required,
            finder_id=card['finder_id'], version=card['version'], field_id=field.id,
            label=clean_posting(field.label)[0], description=clean_posting(field.description)[0],
            drafts=drafts, options=options, can_draft=not options and key != LINKEDIN_KEY,
            can_polish=model_question(field, card['job'], {}, from_notes=True),
            companies=[], count=0, occurrences=[]))
        if card['job']['company'] not in group['companies']:
            group['companies'].append(card['job']['company'])
        group['required'] |= field.required
        group['count'] += 1
        group['occurrences'].append(dict(finder_id=card['finder_id'], field_id=field.id))
    visible = (group for group in groups.values() if finder_id is not None or group['required'])
    return sorted(visible, key=lambda group: (not group['required'], -group['count'],
                                                       not group['can_draft']))


def save_fact(store, scope, finder_id, version, field_id, choice=None, raw_thoughts=None, edited_answer=None):
    match = next((row for row in open_fields(store, scope, finder_id)
                  if row.field.id == field_id and row.card['version'] == version), None)
    if not match:
        raise FactError('This question changed. Reload your applications.')
    card, form, field, key, options, drafts = match
    if is_company_prompt(field, card['job']['company']):
        raise FactError('Review this company question on the application.')
    job = card['job']
    key = intake_key(field, job, key)
    if edited_answer is not None:
        if choice is not None or raw_thoughts is not None or options or not edited_answer.strip():
            raise FactError('Save a single answer to an open-ended question.')
        text = quote = edited_answer.strip()
    elif choice is not None:
        if raw_thoughts is not None or choice not in [*drafts, *options]:
            raise FactError('Pick one of the offered answers.')
        text = quote = choice
    else:
        quote = (raw_thoughts or '').strip()
        if options or not quote:
            raise FactError('Choose an answer or add your thoughts.')
        if key == LINKEDIN_KEY or not model_question(field, job, {}, from_notes=True):
            text = quote
        else:
            try:
                text, run_id = condense(store, scope, card, field, quote)
            except FactError:
                raise
            except Exception as exc:
                raise FactError('Could not draft and check this answer. Check your provider in Settings and retry.') from exc
            card['answer_draft_run_id'] = run_id
            card['cost_usd'] = card.get('cost_usd', 0) + store.run_cost(scope, run_id)['estimated_usd']
    if not options:
        text = normalize_edit(field, text)
    if not valid_value(field, text):
        if key == LINKEDIN_KEY:
            raise FactError('Enter a LinkedIn profile URL.')
        # Keep free text on this card until it can safely become a reusable fact.
        try:
            decide(store, scope, finder_id, action='save', version=version, edits={field_id: text})
        except ValueError as exc:
            raise FactError('This card changed. Reload your applications.') from exc
        return {'answer': text}
    key = response_storage_key(field, job, key, text, quote)
    if not key:
        raise FactError('Save this answer on the application card.')
    reference = f'finder-{finder_id}/{field.id}' if key.startswith(FACT_PREFIX) else field.label
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        current = _card(db, scope, finder_id)
        if current['version'] != version or not can_write_drafts(db, scope, current, include_offline=True):
            raise FactError('This card changed. Reload your applications.')
        if db.execute("SELECT 1 FROM profile_facts WHERE scope=? AND key=? AND status='active'", (scope, key)).fetchone():
            raise FactError('You’ve already answered this question. Reload your applications.')
        fact = _replace(db, scope, dict(category=key.split('.', 1)[0], key=key, value=text, quote=quote,
                                       source_kind='interview', source_ref=reference, confidence=1.0), now())
        card['answers'][field_id] = response_draft(field, fact).model_dump()
        blanks = missing(form, card['answers'])
        transition(db, scope, card, 'needs_you' if blanks else 'ready', missing=blanks)
    return {'answer': text}
