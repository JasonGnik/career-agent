"""Apply checked feedback to immutable packet snapshots and their rendered attachments."""
from copy import deepcopy
import json

from .cover_feedback import refresh_paragraphs, revise_cover
from .cover_letter import posting_evidence, voice_samples
from .packet_materials import editable_applications, packet_inputs, read_packet, save_packet
from .packet_revision import base_version, units
from .packet_writing import packet_run
from .profile_facts import profile_facts
from .profile_projection import usable
from .review_packets import render_packet_files, select_review_focus
from .store import ident, now
from .tailoring_agent import revise_resume
from .tailoring_keywords import keyword_hits


class PacketNotFound(LookupError):
    pass


def _current(store, scope, job_id, expected, target):
    packet = read_packet(store, scope, job_id)
    if packet is None:
        raise PacketNotFound('Review packet not found.')
    if expected and expected != packet['draft_version']:
        raise ValueError('Packet changed. Reload the packet before editing.')
    if packet['input_hash'] != packet_inputs(store, scope, job_id):
        raise ValueError('The job or profile facts changed. Rebuild the packet before editing.')
    store.assert_job_usable(scope, store.get(scope, 'job', job_id))
    with store.db() as db:
        editable_applications(db, scope, job_id)
    if target and target.index >= len(units(packet, target.document)):
        raise ValueError('Target index is outside the current document.')
    return packet


def _refresh_document(packet, document, replacements):
    rows = units(packet, document)
    material = packet['resume' if document == 'resume' else 'cover_letter']
    replaced_flags = {flag for i in replacements for flag in rows[i]['flags']}
    for i, replacement in replacements.items():
        rows[i] = replacement
    retained = [flag for flag in material['flags'] if flag not in replaced_flags]
    material['flags'] = list(dict.fromkeys([*retained, *(flag for row in rows for flag in row['flags'])]))
    if document == 'cover':
        refresh_paragraphs(material)
        if 'posting' not in packet['evidence'] and any('posting' in row['fact_ids'] for row in rows):
            packet['evidence']['posting'] = posting_evidence(dict(packet['job'], id=packet['job_id']))
        return
    resume = packet['resume']
    # The immutable build version retains its gate scores. An owner edit changes
    # the document those scores describe.
    if gate := resume.pop('gate', None):
        resume['flags'] = [flag for flag in resume['flags'] if flag != gate.get('message')]
    for change in resume['diff']:
        i = change['new_index']
        if i not in replacements:
            continue
        line = rows[i]
        status = 'unchanged' if i == change['old_index'] else 'reordered'
        if change['old_index'] is None:
            status = 'added'
        elif change['before'] != line['text']:
            status = 'reworded'
        resume['summary'][change['status']] -= 1
        resume['summary'][status] += 1
        change.update(status=status, after=line['text'], keywords_hit=keyword_hits(line['text'], resume['keywords']),
                      verdict=line.get('verdict', 'source'), **{k: line[k] for k in ('claims', 'fact_ids', 'flags', 'grounded')})
    keywords = resume['keywords']
    hits = {term for row in rows for term in keyword_hits(row['text'], keywords)}
    resume['coverage']['after'] = sum(keywords[k] for k in hits) / max(1, sum(keywords.values()))


def _publish(store, scope, current, content, event):
    version = current['draft_version']
    content = {k: v for k, v in content.items() if k not in ('content_hash', 'draft_version')}
    rendered = {}
    if event['verdict'] != 'unsupported':
        content.update(feedback_base=event['base_version'], feedback_id=event['id'])
        content['review_focus'], content['review_focus_reason'] = select_review_focus(
            content['resume'], content['cover_letter'], content['answers'], content['criteria'],
            form_available=content['form'] is not None)
        rendered, content['file_hashes'] = render_packet_files(content['resume'], content['cover_letter'])
    event.update(timestamp=now(), previous_version=version, previous_base_version=base_version(current), job_id=current['job_id'])
    packet = save_packet(store, scope, content, rendered, version, feedback=event)
    return dict(packet=packet, feedback={**event, 'version': packet['draft_version']})


def apply_feedback(store, scope, job_id, request):
    packet = _current(store, scope, job_id, request.expected_version, request.target)
    facts = {f['id']: f for f in profile_facts(store, scope) if usable(f) and f['id'] in packet['evidence']}
    rid = ident()
    with packet_run(store, scope, {**packet['job'], 'id': job_id}, packet['input_hash'], rid, 'Review packet feedback') as call:
        def cost():
            return store.run_cost(scope, rid)['estimated_usd']
        doc = request.target.document
        if doc == 'cover':
            rows = revise_cover(call, packet, request, facts, cost, samples=voice_samples(store, scope))
        else:
            rows = revise_resume(call, packet, request, facts, cost)
        verdict = rows[0]['verdict']
        content = deepcopy(packet)
        if verdict == 'accepted':
            originals = units(packet, doc)
            replacements = {}
            for change in rows:
                i = change['index']
                unit = dict(originals[i], text=change['after'], claims=change['claims'], fact_ids=change['fact_ids'],
                            grounded=True, verdict='supported', flags=[])
                if doc == 'cover':
                    unit.pop('attempt', None)  # The original generation attempts remain in the packet audit.
                    unit.update(kind=change['kind'], classification=change['classification'], reason=change['reason'], retried_step=change['retried_step'])
                replacements[i] = unit
            _refresh_document(content, doc, replacements)
        event = dict(id=rid, base_version=base_version(packet), instruction=request.instruction, scope=request.scope,
                     target=request.target.model_dump(), verdict=verdict, changes=rows, cost_usd=cost())
        return _publish(store, scope, packet, content, event)


def feedback_history(store, scope, job_id):
    with store.db() as db:
        db.execute('BEGIN')
        head = db.execute("""SELECT json_extract(payload, '$.draft_version') FROM records
            WHERE scope=? AND kind='review_packet_head' AND id=?""", (scope, job_id)).fetchone()
        if head is None:
            raise PacketNotFound('Review packet not found.')
        rows = db.execute("""SELECT payload FROM records WHERE scope=? AND kind='packet_feedback'
            AND json_extract(payload, '$.job_id')=? ORDER BY rowid DESC""", (scope, job_id))
        events = [json.loads(row[0]) for row in rows]
        versions = db.execute("""SELECT id, created_at FROM records WHERE scope=? AND kind='review_packet'
            AND json_extract(payload, '$.content.job_id')=? ORDER BY rowid DESC""", (scope, job_id))
        return dict(version=head[0], events=events, versions=[dict(v) for v in versions])


def revert_feedback(store, scope, job_id, request):
    packet = _current(store, scope, job_id, request.expected_version, request.target)
    prior = read_packet(store, scope, job_id, request.version)
    if prior['input_hash'] != packet['input_hash']:
        raise ValueError('This version used different job or profile evidence.')
    target = request.target
    if target and base_version(packet) != base_version(prior):
        raise ValueError('This line belongs to a different base packet.')
    content = deepcopy(packet) if target else prior
    changes = []
    for doc in ([target.document] if target else ['resume', 'cover']):
        current, saved = units(packet, doc), units(prior, doc)
        for i in ([target.index] if target else range(max(len(current), len(saved)))):
            old, new = current[i] if i < len(current) else {}, saved[i] if i < len(saved) else {}
            if old == new:
                continue
            changes.append(dict(document=doc, index=i, before=old.get('text'), after=new.get('text'),
                                verdict='reverted', reason='Restored the saved version.', claims=new.get('claims', []),
                                fact_ids=new.get('fact_ids', []), cost_usd=0))
        if target:
            _refresh_document(content, doc, {target.index: saved[target.index]})
    if (target and not changes) or request.version == packet['draft_version']:
        raise ValueError('The selected version already matches the current wording.')
    event = dict(id=ident(), instruction='Revert', restored_from=request.version, base_version=base_version(content),
                 scope='line' if target else 'packet', target=target.model_dump() if target else None,
                 verdict='reverted', changes=changes, cost_usd=0)
    return _publish(store, scope, packet, content, event)
