"""One joint writing pass and one inexpensive evidence review, charged to the prep run."""
import re
from io import BytesIO
from xml.sax.saxutils import escape

from pydantic import Field
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph as PdfParagraph

from .claim_checker import Step
from .cover_letter import Paragraph, Sentence, STYLE, posting_context
from .models import StrictModel
from .posting_guard import clean_posting
from .writing import check_numbers


class Response(StrictModel):
    field_id: str
    answer: Sentence


class Materials(StrictModel):
    paragraphs: list[Paragraph] = Field(max_length=3)
    responses: list[Response]


class Audit(StrictModel):
    supported_indices: list[int]


WRITE = Step('draft_apply_card', Materials,
    'Write a 150–220 word letter in three short paragraphs for this company and role. '
    'Use a concrete work example and explain how it relates. Avoid clichés, thrilled, distinctive posting '
    'voice words and any five-word lift from the posting. Omit the letter if the posting requires personal '
    'writing or prohibits it. Answer the listed questions together, omitting any without evidence. '
    'Use only supplied candidate facts and cite their IDs. ' + STYLE,
    None, 2400, 'structured_writing', 'CAREER_COVER_MODEL')
AUDIT = Step('check_apply_card', Audit,
    'Return indices only for fully supported units. Each candidate claim must follow from its cited facts. '
    'Check actors, scope, causality, tools and numbers. Employer claims must follow from the posting. '
    'Allow simple prospective interest. Reject invented personal motivations, employer marketing language, '
    'contradictions and answers that do not address the question.', None, 500, 'writing_review', 'CAREER_COVER_MODEL')


def grams(text):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(*(words[i:] for i in range(5))))


def write_materials(call, job, facts, questions):
    posting = posting_context(job)
    description, flagged = clean_posting(posting['description'])
    posting['description'] = description[:7500]
    safe_questions = {}
    for field in questions:
        label, suspicious = clean_posting(' '.join((field.label, field.description)).strip())
        if not suspicious:
            safe_questions[field.id] = label[:600]
    if flagged or job.get('posting_flag') or not facts:
        return '', {}, [], ['Writing needs review because posting or profile evidence is unavailable or flagged.']
    # Keep the most relevant source quotes within the cheap model's input budget.
    terms = set(re.findall(r'[a-z]{4,}', (description + ' ' + ' '.join(safe_questions.values())).lower()))
    def relevance(fact):
        return len(terms.intersection(re.findall(r'[a-z]{4,}', str(fact['quote']).lower())))
    selected = sorted(facts, key=relevance, reverse=True)[:24]
    evidence = {f['id']: {'id': f['id'], 'quote': f['quote'][:340]} for f in selected}
    draft = WRITE.run(call, dict(posting=posting, questions=safe_questions, facts=list(evidence.values())))
    units = [(i, s) for i, p in enumerate(draft.paragraphs) for s in p.sentences]
    units += [(r.field_id, r.answer) for r in draft.responses if r.field_id in safe_questions]
    overlap = grams(description)
    candidates = {}
    for i, (target, s) in enumerate(units):
        if (isinstance(target, str) and not s.fact_ids or set(s.fact_ids) - evidence.keys() or grams(s.text) & overlap or
                re.search(r'\b(passionate|thrilled|i am writing to express)\b', s.text, re.I)):
            continue
        refs = [evidence[k] for k in s.fact_ids]
        try:
            check_numbers(s.text, [*refs, {'quote': description}])
        except ValueError:
            continue
        candidates[i] = dict(index=i, text=s.text, fact_ids=s.fact_ids, question=safe_questions.get(target))
    cited = {key for unit in candidates.values() for key in unit['fact_ids']}
    accepted = set(AUDIT.run(call, dict(posting=posting, facts=[evidence[k] for k in sorted(cited)],
                   units=list(candidates.values()))).supported_indices
                   ) & candidates.keys() if candidates else set()
    paragraphs = [[] for _ in draft.paragraphs]
    answers, citations = {}, []
    for i in sorted(accepted):
        target, sentence = units[i]
        if isinstance(target, int):
            paragraphs[target].append(sentence.text)
        else:
            answers[target] = (sentence.text, [evidence[k] for k in sentence.fact_ids])
        citations.append({'target': target, **sentence.model_dump()})
    flags = ['Some proposed wording failed grounding or style checks.'] if len(accepted) < len(units) else []
    letter = '\n\n'.join(' '.join(p) for p in paragraphs if p)
    if not 150 <= len(letter.split()) <= 220 or sum(bool(p) for p in paragraphs) != 3:
        flags.append('Review letter length and paragraph structure.')
    return letter, answers, citations, flags


def letter_pdf(text):
    """Fit the reviewed text on one US Letter page. Reject edits that would clip."""
    data = BytesIO()
    canvas = Canvas(data, pagesize=(612, 792))
    for size in (12, 11, 10):
        style = ParagraphStyle('Letter', fontName='Helvetica', fontSize=size, leading=size * 1.5)
        paragraphs = [PdfParagraph(escape(p).replace('\n', '<br/>'), style) for p in text.split('\n\n')]
        heights = [p.wrap(468, 660)[1] for p in paragraphs]
        if sum(heights) + 12 * len(heights) <= 660:
            break
    else:
        raise ValueError('Shorten the cover letter to fit one page.')
    y = 720
    for paragraph, height in zip(paragraphs, heights):
        y -= height
        paragraph.drawOn(canvas, 72, y)
        y -= 12
    canvas.save()
    return data.getvalue()
