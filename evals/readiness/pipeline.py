"""Prepare, draft and press Apply once in a disposable, single-posting data copy."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from career_agent import apply_deck as deck
from guard import SchemaTransport


def fresh_job(store, row):
    url = row['url']
    with store.db() as db:
        [(scope,)] = db.execute("SELECT DISTINCT scope FROM records WHERE kind='apply_card'").fetchall()
        found = db.execute("""SELECT id FROM finder_jobs WHERE scope=?
            AND json_extract(posting,'$.employer_url')=? ORDER BY id LIMIT 1""", (scope, url)).fetchone()
        if found:
            job_id = found[0]
        else:
            posting = deck.parse_deck_posting(url)
            company = posting.board if posting else urlsplit(url).hostname
            job = dict(company=company, title='', location='', description='', url=url,
                       employer_url=url, ats=row['ats'], board=company, route=row['ats'])
            job_id = db.execute("""INSERT INTO finder_jobs
                (scope,run_id,canonical_url,company_key,route,posting,created_at,overall)
                VALUES (?,?,?,?,?,?,?,?)""", (scope, deck.ident(), url, company, row['ats'],
                                             json.dumps(job), deck.now(), 0)).lastrowid
        # The scratch DB keeps profile and answer memory but starts with a fresh preparation queue.
        db.execute("DELETE FROM weekly_picks WHERE scope=?", (scope,))
        db.execute("""DELETE FROM runs WHERE scope=? AND json_extract(payload,'$.agent')='apply_deck'
                      AND json_extract(payload,'$.stage')='prepare'""", (scope,))
        db.execute("""DELETE FROM records WHERE scope=? AND
            (kind IN ('application_essays','claim_response','experience_draft_v1','draft_retry')
             OR (kind IN ('apply_card','application','submission_attempt') AND id=?)
             OR (kind=? AND id=?))""", (scope, deck.app_id(job_id), deck.LABEL_KIND, str(job_id)))
        db.execute("UPDATE finder_jobs SET status='new', feedback=NULL WHERE scope=? AND id=?", (scope, job_id))
    return scope, job_id


def prepare(data: Path, row: dict, save, log):
    if 'CAREER_ALLOW_SUBMIT' in os.environ or deck.submit_enabled():
        raise RuntimeError('Submit must be disabled')
    if (data / 'provider.json').exists() or (data / 'google').exists():
        raise ValueError('Use a disposable data copy without provider or mail credentials')
    os.environ['CAREER_WORKDAY_DRAFT_ONLY'] = '1'
    store = deck.Store(data)
    scope, job_id = fresh_job(store, row)
    state = {'prep': 'starting'}
    save('pipeline', state)
    pending = deck.enqueue_prep(store, scope, job_id, from_review=True)
    run = dict(id=pending['prep_run_id'], scope=scope, payload=dict(stage='prepare', finder_id=job_id))

    def read(posting):
        return deck.read_deck_form(posting, transport=SchemaTransport())

    card = deck.execute_deck(store, run, reader=read, transport=SchemaTransport())
    state.update(prep=card['status'], reason=card.get('reason', ''))
    save('pipeline', state)
    log({'event': 'prep', 'status': card['status']})
    if card['status'] not in ('ready', 'needs_you'):
        return card
    state['draft'] = deck.draft_card_answers(store, scope, job_id)
    save('pipeline', state)
    review = deck.cache_prepared_review(store, scope, job_id)
    reviewed = {key: review['answers'][key]['value'] for key in review['review_question_ids']}
    state.update(review_snapshot=review['review_snapshot'], answers=review['answers'],
                 missing_labels=review.get('missing_labels', []), review_flags=review.get('flags', []),
                 missing=review['missing'], draft_pending=review.get('draft_pending', False),
                 submitted_to_review=reviewed, apply='pressed')
    save('pipeline', state)
    log({'event': 'apply_pressed', 'draft': state['draft']})
    try:
        card = deck.decide(store, scope, job_id, action='accept', version=review['version'],
                           reviewed_answers=reviewed, reviewed_snapshot=review['review_snapshot'],
                           live=False)
    except ValueError as exc:
        state.update(apply='rejected', reason=str(exc))
        save('pipeline', state)
        return {**review, 'reason': str(exc)}
    if card.get('authorized_submit') or card['status'] != 'filling':
        raise RuntimeError('Unexpected Apply dispatch state')
    state.update(apply='accepted', answers=card['answers'], missing=card['missing'],
                 hashes=card['hashes'], accepted_at=card['accepted_at'])
    save('pipeline', state)
    log({'event': 'apply_accepted'})
    return card
