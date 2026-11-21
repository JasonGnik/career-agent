"""Feedback adapter for the current packet writer's indexed sentences and paragraphs."""
from .packet_revision import revise_wording


def revise_cover(call, packet, request, facts, cost):
    sentences = packet['cover_letter']['sentences']
    indices = range(len(sentences)) if request.scope == 'document' else [request.target.index]
    evidence = {fid for row in [*packet['resume']['lines'], *sentences] if row.get('section') != 'Contact'
                for fid in row['fact_ids'] if fid in facts}
    allowed = dict.fromkeys(indices, evidence)
    return revise_wording(call, packet, request, facts, cost, allowed, allow_interest=True)


def refresh_paragraphs(cover, changed_indices):
    sentences = cover['sentences']
    for i in changed_indices:
        sentences[i]['kind'] = 'qualification' if sentences[i]['fact_ids'] else 'interest'
    cover['paragraphs'] = [' '.join(s['text'] for s in sentences if s['paragraph_index'] == i)
                           for i in range(len(cover['paragraphs']))]
    cover['text'] = '\n\n'.join(cover['paragraphs'])
