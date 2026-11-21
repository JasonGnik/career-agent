"""Scripted writer and reviewer for synthetic cover-letter tests."""
def sentence(text, *ids):
    return dict(text=text, fact_ids=list(ids))


def paragraph(purpose, *sentences):
    return dict(purpose=purpose, sentences=list(sentences))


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
    if name == 'check_atomic_claims':
        ids = [f['id'] for f in context['cited_facts']]
        basis = 'employer' if ids == ['posting'] else 'candidate' if ids else 'motivation'
        return dict(claims=[dict(text=context['line'], types=['plain'], basis=basis, fact_ids=ids,
                                 analysis='Matches the supplied evidence or expresses interest. CONCLUSION: supported',
                                 verdict='supported')])
    raise AssertionError(name)


def cover_call(step, context):
    return cover_response(step.name, context)
