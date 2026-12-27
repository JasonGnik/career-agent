"""Ask only about real outstanding controls. Bind a reply to the exact posting and question."""
import hashlib
import json
import re
from collections import Counter
from functools import cache

from .application_judgment import normalize, question_category
from .ats_consent import human_only
from .posting_guard import clean_posting

PREFIX = 'application.response.form_'


def field_key(form, field, selected=''):
    identity = [form.apply_url, form.job_id, form.title, form.country, form.locations, field.model_dump(), selected]
    return 'form_' + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def follows_country(field):
    return normalize(field.label).rstrip('?.: ').endswith('to work in this location')


def _prompt(form, field):
    if (not field.required or field.file_upload or field.alternative_group or field.survey
            or field.type not in ('text', 'textarea', 'boolean', 'single_select', 'multi_select', 'location')
            or normalize(field.label) in ('', 'yes', 'no', 'other') or human_only(field)
            or question_category(field.label) in ('consent', 'demographic')
            or re.search(r'\b(?:captcha|attention check|previous response|if yes|if no)\b', field.label, re.I)):
        return None
    label, flagged = clean_posting(field.label)
    description, warning = clean_posting(field.description)
    if flagged or warning or not label:
        return None
    choices = []
    if field.type == 'boolean':
        choices = ['Yes', 'No']
    elif field.type in ('single_select', 'multi_select'):
        choices = [o.label for o in field.options if o.value and o.label.strip()]
        if not choices or len(set(map(normalize, choices))) != len(choices):
            return None
        if any(clean_posting(option)[1] for option in choices):
            return None
    context = ' · '.join(filter(None, (form.board, form.title, ', '.join(form.locations))))
    return dict(label=label, description=f'{context}. {description}'.strip(), group=f'For {form.board} · {form.title}',
                kind='choice' if choices else 'text', options={option: option for option in choices})


def open_questions(store, scope, values):
    from .apply_deck import answered_fields, prepared_review_form, review_profile
    from .review_capacity import released_picks
    from .ats_drafting import Answer
    from .deck_answers import answer_memory, narrative_question, selected_country_label
    from .finder.searches import searches, setting_key

    @cache
    def candidate():
        return review_profile(store, scope)

    @cache
    def memories():
        return answer_memory(store, scope)

    released = set()
    with store.db() as db:
        for search in searches(store, scope):
            if store.get(scope, 'settings', setting_key('finder_pool', search['id'])):
                released.update(released_picks(db, scope, search['id']))
    saved = any(key.startswith('form_') for key in values)
    questions = {}
    for card in store.all(scope, 'apply_card'):
        if (card.get('status') not in ('needs_you', 'ready') or not card.get('form')
                or card['job'].get('posting_flag') or card['form'].get('risk_flags')):
            continue
        active = card.get('finder_id') not in released
        if not active and not saved:
            continue
        saved_answers = card.get('answers') or {}
        card['answers'] = {f['id']: Answer.model_validate(saved_answers.get(f['id']) or {}).model_dump()
                           for f in card['form']['fields']}
        form = prepared_review_form(card, card['job'], candidate, memories)
        answered = answered_fields(form, card, candidate(), include_drafts=False)
        labels = Counter(normalize(field.label) for field in form.fields)
        for index, field in enumerate(form.fields):
            if labels[normalize(field.label)] != 1:
                continue
            if prompt := _prompt(form, field):
                selected = ''
                selection_changed = False
                if follows_country(field):
                    previous = form.fields[index - 1]
                    if not index or normalize(previous.label).rstrip('?.: ') != 'which country do you intend to work from':
                        continue
                    selected = values.get(field_key(form, previous))
                    if not selected:
                        continue
                    prompt['description'] = f'For {selected}. ' + prompt['description']
                    selection_changed = selected != selected_country_label(previous, card['answers'])
                key = field_key(form, field, selected)
                unresolved = field.id not in answered and not narrative_question(field, card['job']['company'])
                if key in values or (active and (selection_changed or unresolved)):
                    questions[key] = prompt
    return questions


def dictated_answer(field, text):
    if not field['options']:
        return text.strip()
    said = normalize(text).rstrip(' .')
    return next((value for value in field['options'] if normalize(value).rstrip(' .') == said), None)
