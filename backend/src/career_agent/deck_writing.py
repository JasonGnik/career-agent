"""One joint writing pass and one inexpensive evidence review, charged to the prep run."""
import re
from io import BytesIO
from xml.sax.saxutils import escape

from pydantic import Field
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph as PdfParagraph

from .application_judgment import question_category
from .claim_checker import Step, sentence_texts
from .cover_letter import Paragraph, STYLE, posting_context
from .models import StrictModel
from .posting_guard import clean_posting
from .writing import check_numbers


class ProseAnswer(StrictModel):
    text: str = Field(min_length=1, max_length=2400, description='Complete response. Use 2–3 sentences for motivation questions.')
    fact_ids: list[str] = Field(min_length=1, description='Profile evidence supporting this response.')


class Response(StrictModel):
    field_id: str
    answer: ProseAnswer


class Materials(StrictModel):
    paragraphs: list[Paragraph] = Field(max_length=4)
    responses: list[Response]


class Audit(StrictModel):
    supported_indices: list[int]


WRITE = Step('draft_apply_card', Materials,
    'Write the body of a 170–280 word letter, aiming for 190–230 words. We add the greeting and signature. '
    'Opening: name the exact role and company, and give a concrete reason for interest grounded in one '
    'piece of work from the posting. In one or two evidence paragraphs, connect two or three distinct needs '
    'from the posting to examples supported by the cited facts. Describe what the applicant did and how '
    'it would apply here, paraphrased in everyday language. Do not recite or copy resume bullets. '
    'Finish with a brief conversational close. Avoid clichés, buzzwords, thrilled, distinctive posting '
    'voice words and any five-word lift from the posting. Omit the letter if the posting requires personal '
    'writing or prohibits it. Return a response for each listed field ID when supported. For each motivation '
    'question, including optional ones, write two or three sentences: identify a specific part of the posted '
    'work, then relate it to one cited example. Describe interest prospectively. Never invent personal history. '
    'Use only supplied candidate facts and cite their IDs. ' + STYLE,
    None, 2400, 'structured_writing', 'CAREER_COVER_MODEL')
AUDIT = Step('check_apply_card', Audit,
    'Return indices only for fully supported units. Each candidate claim must follow from its cited facts. '
    'Check actors, scope, causality, tools and numbers. Employer claims must follow from the posting. '
    'Allow simple prospective interest. Reject invented personal motivations, employer marketing language, '
    'contradictions and answers that do not address the question. For the opening, check that the reason for '
    'interest is specific to the posted work. Evidence paragraphs should connect evidence to that work. '
    'Do not require a citation for greetings, offers to discuss the work, or simple expressions of thanks.',
    None, 500, 'writing_review', 'CAREER_COVER_MODEL')


def grams(text, size=5):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(*(words[i:] for i in range(size))))


def write_materials(call, job, facts, questions, applicant_name=''):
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
    motivations = {f.id for f in questions if f.id in safe_questions and question_category(f.label) == 'motivation'}
    draft = WRITE.run(call, dict(posting=posting, questions=safe_questions, motivation_ids=sorted(motivations),
                                 facts=list(evidence.values())))
    units = [(i, s) for i, p in enumerate(draft.paragraphs) for s in p.sentences]
    units += [(r.field_id, r.answer) for r in draft.responses if r.field_id in safe_questions]
    company, title = posting.get('company',''), posting.get('title','')
    def without_names(text):
        for name in (title, company):
            if name:
                text = re.sub(re.escape(name), ' ', text, flags=re.I)
        return text
    overlap = grams(without_names(description))
    resume_phrases = set().union(*(grams(row['quote'], 8) for row in evidence.values()))
    short_bullets = [grams(row['quote']) for row in evidence.values() if 5 <= len(row['quote'].split()) < 8]
    candidates = {}
    for i, (target, s) in enumerate(units):
        if target in motivations and not 2 <= len(list(sentence_texts(s.text))) <= 3:
            continue
        if (isinstance(target, str) and not s.fact_ids or set(s.fact_ids) - evidence.keys()
                or grams(without_names(s.text)) & overlap or grams(s.text, 8) & resume_phrases
                or any(bullet and bullet <= grams(s.text) for bullet in short_bullets) or
                re.search(r'\b(passionate|thrilled|i am writing to express)\b', s.text, re.I)):
            continue
        refs = [evidence[k] for k in s.fact_ids]
        try:
            check_numbers(s.text, [*refs, {'quote': ' '.join((description, company, title))}])
        except ValueError:
            continue
        candidates[i] = dict(index=i, text=s.text, fact_ids=s.fact_ids, question=safe_questions.get(target),
                             purpose=draft.paragraphs[target].purpose if isinstance(target, int) else 'answer')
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
    if motivations - answers.keys():
        flags.append('A motivation answer needs your input after evidence review.')
    purposes = [p.purpose for p in draft.paragraphs]
    body = '\n\n'.join(' '.join(p) for p in paragraphs)
    opening = ' '.join(paragraphs[0]).casefold() if paragraphs else ''
    signature = 'Best regards,' + ('\n' + applicant_name if applicant_name else '')
    letter = f'Dear {company} hiring team,\n\n{body}\n\n{signature}'
    has_evidence = any(isinstance(c['target'], int) and purposes[c['target']] == 'evidence' and c['fact_ids']
                       for c in citations)
    if (not company or not title or not all(paragraphs) or not has_evidence
            or purposes not in (['opening','evidence','closing'], ['opening','evidence','evidence','closing'])
            or any(name.casefold() not in opening for name in (company, title))
            or not 170 <= len(letter.split()) <= 280):
        letter = ''
        flags.append('The letter failed its structure or length check. Supply or edit the letter before upload.')
    elif not applicant_name:
        flags.append('Add your name to the letter signature.')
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
