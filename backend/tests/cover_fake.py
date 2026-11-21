"""Scripted writer and reviewer for synthetic cover-letter tests."""
def sentence(text, *ids):
    return dict(text=text, fact_ids=list(ids))


def paragraph(purpose, *sentences):
    return dict(purpose=purpose, sentences=list(sentences))


def batch_response(context, respond):
    return dict(units=[dict(unit=u['unit'], **respond({**u, 'cover_letter': True, 'cited_facts': [
        f for f in context['cited_facts'] if f['id'] in u['eligible_ids']]})) for u in context['units']])


def cover_basis(line, ids):
    if any(fid != 'posting' for fid in ids):
        return 'candidate', [fid for fid in ids if fid != 'posting']
    if line.lower().startswith(('your ', 'the opening')):
        return 'employer', ['posting']
    return 'motivation', []


def cover_response(name, context):
    if name == 'read_letter_instructions':
        return dict(state='optional', quotes=[], max_words=None, max_characters=None)
    if name == 'write_cover_letter':
        skill = next(f for f in context['profile_facts'] if f['key'].startswith('skills.'))
        return dict(paragraphs=[
            paragraph('opening', sentence('Your posting describes the ' + context['posting']['title'] + ' role.', 'posting')),
            paragraph('evidence', sentence('My skills include ' + skill['value'] + '.', skill['id'])),
            paragraph('evidence', sentence('I would bring that perspective to the role.', 'none')),
            paragraph('closing', sentence("I'd welcome the chance to discuss the work.", 'none'))])
    if name == 'check_atomic_claims_batch':
        return batch_response(context, lambda unit: cover_response('check_atomic_claims', unit))
    if name == 'check_atomic_claims':
        ids = [f['id'] for f in context['cited_facts']]
        basis, ids = cover_basis(context['line'], ids)
        return dict(claims=[dict(text=context['line'], types=['plain'], basis=basis, fact_ids=ids,
                                 analysis='Matches the supplied evidence or expresses interest. CONCLUSION: supported',
                                 verdict='supported')])
    raise AssertionError(name)


def cover_call(step, context):
    return cover_response(step.name, context)
