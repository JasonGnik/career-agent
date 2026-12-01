"""Fill only the two employer-specific slots of a private, candidate-authored letter."""
import re

from pydantic import field_validator

from .claim_checker import Step, sentence_texts
from .cover_letter import posting_context, posting_fact
from .models import StrictModel
from .posting_guard import clean_posting
from .providers import BudgetStop
from .quantities import quantities


class Selection(StrictModel):
    reason: str
    proof_id: str

    @field_validator('reason')
    @classmethod
    def strip_period(cls, value):
        return value.strip().removesuffix('.').rstrip()


SELECT = Step('select_letter_proof', Selection,
    'Choose the best matching proof_id from the supplied proof points. For reason, use only the posting. '
    'Do not mention the proof point or the applicant in the reason. '
    'Write a noun phrase that completes “What stands out to me is {reason}.” Return only the phrase in reason. '
    'For length, aim for 12-20 words, never more than 30. Lowercase is fine. Use no numbers, first person or trailing period. '
    'Paraphrase the posted work without copying five consecutive words. Examples of the requested form:\n'
    '“the chance to embed with client engineering teams and turn messy enterprise data into clear answers about AI value”\n'
    '“owning technical evaluations from first demo through security review for mid-market IT buyers”',
    None, 160, 'structured_writing', 'CAREER_COVER_MODEL')


def grams(text, size=5):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(*(words[i:] for i in range(size))))


def parse_template(text):
    sections = re.split(r'^## Proof points[ \t]*$', text, flags=re.M)
    if len(sections) != 2 or not sections[0].strip():
        raise ValueError('Include the letter followed by one ## Proof points heading.')
    proofs = {}
    for line in sections[1].splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'- ([^:\s]+): (.+)', line)
        if not match or not match[2].strip() or match[1] in proofs:
            raise ValueError('Use a unique “- id: text” line for each proof point.')
        proofs[match[1]] = match[2]
    if not proofs:
        raise ValueError('Add at least one proof point.')
    return sections[0].strip('\n'), proofs


def selection_issue(selection, proofs, posting_grams):
    reason = selection.reason
    if selection.proof_id not in proofs:
        return 'Choose an ID from the supplied proof points.'
    word_count = len(reason.split())
    if word_count > 30:
        return f'The reason was {word_count} words. Shorten the employer-work noun phrase to at most 30 words.'
    if (not re.search(r'\w', reason) or '\n' in reason or reason.endswith(('.', '!', '?', ':', ';', ','))
            or len(list(sentence_texts(reason))) != 1):
        return 'Supply one noun phrase that completes “What stands out to me is …”.'
    if quantities(reason):
        return 'Remove numbers from the reason.'
    if (re.search(r'\b(i|my|me|mine|myself|we|our|ours|ourselves|applicant|candidate)\b', reason, re.I)
            or re.search(r'\bus\b', reason)):
        return 'Describe the posted work without referring to the applicant.'
    phrases = grams(reason)
    if phrases & posting_grams:
        return 'Paraphrase the posting without copying five consecutive words.'
    if any(phrases & grams(proof) for proof in proofs.values()):
        return 'Remove the wording from the proof point. Describe only the employer’s posted work.'
    return ''


def template_letter(path, call, job, name, fields):
    try:
        body, proofs = parse_template(path.read_text(encoding='utf-8'))
    except (ValueError, OSError) as exc:
        detail = str(exc) if type(exc) is ValueError else 'Check the file and its UTF-8 encoding.'
        return '', None, ['Cover letter template needs review. ' + detail]

    posting = posting_context(job)
    description, suspicious = clean_posting(posting['description'])
    posting['description'] = description
    posting['letter_fields'] = [f.model_dump(include={'label', 'description'}) for f in fields]
    instructions = posting_fact(posting)['quote']
    if re.search(r'\b(?:do not|don.t) (?:include|submit|attach) (?:a |your )?cover letter\b|'
                 r'\b(?:personally written|handwritten) cover letter\b|'
                 r'\b(?:do not|don.t) use (?:generative )?AI (?:to (?:write|draft)|for) (?:your |the )?cover letter\b|'
                 r'\bno AI[- ]generated cover letters?\b', instructions, re.I):
        return '', None, ['Cover letter left blank. Review the employer’s writing instructions.']
    overlap = grams(instructions)
    posting['description'] = description[:7500]
    context = dict(posting=posting, proof_points=proofs)
    reason = f"the {job['title']} work described in the posting"
    proof_id = next(iter(proofs))
    issue = 'Posting evidence is unavailable or flagged.'
    if not suspicious and not job.get('posting_flag') and (description or posting.get('requirements')):
        for _ in range(2):
            try:
                selection = SELECT.run(call, context)
                issue = selection_issue(selection, proofs, overlap)
            except BudgetStop:
                issue = 'Writing budget reached.'
                break
            except Exception as exc:
                issue = f'Invalid or unavailable selection ({type(exc).__name__}).'
            if not issue:
                reason, proof_id = selection.reason, selection.proof_id
                break
            context['previous_response_error'] = issue
    flags = ['Cover letter uses the fallback reason and first proof point. ' + issue] if issue else []
    if '{name}' in body and not name:
        flags.append('Cover letter needs your name in the signature.')
    slots = dict(company=job['company'], role=job['title'], name=name, reason=reason, proof=proofs[proof_id])
    letter = re.sub(r'\{(company|role|name|reason|proof)\}', lambda m: slots[m[1]], body)
    return letter, proof_id, flags
