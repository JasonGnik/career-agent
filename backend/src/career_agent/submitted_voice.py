"""Local submitted answers. The writer receives sentence patterns, never the source material."""
import json
import logging
import re
import sqlite3
from heapq import nlargest

from .application_judgment import question_category
from .ats_schema import FormField
from .deck_answers import motivation_question, narrative_question

AGENT = 'submitted_voice'


def category(field, company):
    if question_category(field.label) == 'motivation' or motivation_question(field, company):
        return 'motivation'
    if re.search(r'\b(?:project|built|build|product|ship(?:ped)?)\b', field.label, re.I):
        return 'project'
    if re.search(r'\b(?:a time|challenge|conflict|failure|feedback)\b', field.label, re.I):
        return 'behavioral'
    return 'experience'


def narrative_category(field, job):
    if question_category(field.label) in ('qualification', 'motivation') and narrative_question(field, job['company']):
        return category(field, job['company'])


def submitted_answers(card):
    if not card or card['status'] != 'submitted' or not card.get('submit_clicked'):
        return
    fields = {f['id']: f for f in (card.get('form') or {}).get('fields', [])}
    job = card['job']
    for row in card.get('readback') or []:
        text = row.get('value')
        if row.get('status') != 'filled' or not isinstance(text, str) or not text.strip():
            continue
        key = row['id']
        if row.get('step'):
            topic = row.get('narrative_category')
            edited = row.get('candidate_answer', False)
            draft = None
        elif key in fields:
            field = FormField.model_validate(fields[key])
            topic = narrative_category(field, job)
            answer = card['answers'].get(key, {})
            edited = answer.get('source') == 'job_answer'
            draft = answer['value'] if answer.get('source') == 'model draft' else card.get('original_drafts', {}).get(key)
        else:
            continue
        if topic:
            yield key, dict(question=row['label'], category=topic, company=job['company'], answer=text,
                            original_draft=draft, user_edited=edited and text != draft)


def review_field(label, kind='textarea'):
    return FormField(id=label, name=label, type=kind, raw_type=kind, label=label, required=False)


def reviewed_answers(store, scope, key, pending):
    review = store.get(scope, 'application_review', key)
    if not review or review.get('run_id') != pending['run_id']:
        return
    drafts = {a['question']: a['answer'] for a in review.get('model_assessments', []) if a.get('answer')}
    for index, row in enumerate(review.get('fields', [])):
        if not isinstance(row, dict):
            continue
        text, kind = row.get('value'), row.get('type')
        if kind not in ('text', 'textarea') or not isinstance(text, str) or not text.strip():
            continue
        question = row['label']
        if topic := narrative_category(review_field(question, kind), pending):
            draft = drafts.get(question)
            yield index, dict(question=question, category=topic, company=pending['company'], answer=text,
                              original_draft=draft, user_edited=bool(draft and text != draft))


def flush_submissions(store, scope):
    """Retry interrupted writes without making an ATS confirmation depend on a second database."""
    try:
        for pending in store.all(scope, 'pending_voice'):
            key = pending['id']
            if 'run_id' in pending:
                answers = reviewed_answers(store, scope, key, pending)
            else:
                answers = submitted_answers(store.get(scope, 'apply_card', key))
            for field, details in answers:
                store.episode(scope, f'voice/{key}/{field}', details['category'], details, agent=AGENT)
            with store.db() as db:
                db.execute("DELETE FROM records WHERE scope=? AND kind='pending_voice' AND id=?", (scope, key))
    except sqlite3.Error:
        logging.getLogger(__name__).warning('Submitted voice storage unavailable. Will retry on next draft.')


STYLE_WORDS = set("""
i i'm i've i'd i'll me my mine we we'd we're our us you your it its it's this that that's these those
is was were are be been have had has do did don't didn't would could should can can't want like to
a an the and or but if so as because with by of for in on into from at before after while when
where what why how first then next also just really still instead most much about through more than
""".split())


def pattern(answer):
    text = answer['answer'].replace('’', "'")
    private = set(re.findall(r'\w+', answer['company'].casefold()))
    tokens = re.findall(r"[\w']+|[.?!,:;—]", text[:1000])
    words = [t if t.casefold() not in private and (t.casefold() in STYLE_WORDS or t in '.?!,:;—')
             else '…' for t in tokens]
    shape = re.sub(r'…(?: …)+', '…', ' '.join(words))
    return dict(words=len(text.split()), rhythm=re.sub(r' ([.?!,:;—])', r'\1', shape)[:300])


def keywords(text):
    return set(re.findall(r'\b\w{3,}\b', text.casefold())) - STYLE_WORDS - {
        'describe', 'tell', 'share', 'give', 'example', 'please', 'experience', 'role', 'company'}


def has_voice(store, scope):
    try:
        with store.db(episodes=True) as db:
            return bool(db.execute('SELECT 1 FROM episodes WHERE scope=? AND agent=? LIMIT 1', (scope, AGENT)).fetchone())
    except sqlite3.Error:
        return False


def screening_examples(store, scope, questions, options, job):
    fields = [review_field(q) for q in questions if not options.get(q)]
    prose = [f for f in fields if narrative_category(f, job)]
    return voice_examples(store, scope, prose, job['company']) if prose else {}


def voice_examples(store, scope, questions, company):
    flush_submissions(store, scope)
    try:
        with store.db(episodes=True) as db:
            rows = db.execute("""SELECT details FROM episodes WHERE scope=? AND agent=?
                                 ORDER BY created_at DESC, id""", (scope, AGENT))
            archive = [json.loads(row[0]) for row in rows]
    except sqlite3.Error:
        logging.getLogger(__name__).warning('Submitted voice unavailable. Using the interview sample.')
        return {}
    if not archive:
        return {}
    indexed = [(a, keywords(a['question'] + ' ' + a['answer'])) for a in archive]
    result = {}
    for field in questions:
        topic, terms = category(field, company), keywords(field.label)
        ranked = nlargest(5, indexed, key=lambda pair: (
            pair[0]['category'] == topic, len(terms & pair[1]), pair[0]['user_edited']))
        result[field.id] = [pattern(a) for a, _ in ranked]
    return result
