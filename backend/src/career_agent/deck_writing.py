"""Draft, audit with targeted repairs, and recheck revised units within one prep run."""
import hashlib
import json
import re
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from pydantic import Field
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph as PdfParagraph

from .application_judgment import question_category
from .ats_drafting import Answer
from .claim_checker import RISK_LANGUAGE, Step, check_document, sentence_texts
from .config import settings
from .cover_letter import Paragraph, STYLE, posting_context, posting_fact
from .deck_letter import grounded_letter_text, polish_paragraphs
from .deck_template import grams
from .essay_review import (Audit, BRIEF, CHECK_INTEREST, DAILY, EDIT, INTEREST, POLISH, Responses, VERIFY,
                           WRITE_ANSWERS, check_plans, edit_answers, verify_details)
from .finder.snapshot import apply_posting_details
from .models import StrictModel
from .posting_guard import clean_posting
from .profile_prose import profile_prose
from .providers import BudgetStop, ProviderLimit
from .quantities import quantities
from .writing import check_numbers


class Materials(Responses):
    paragraphs: list[Paragraph]


class Repair(StrictModel):
    index: int
    reason: str
    text: str = Field(max_length=2400, description='Replacement wording, or empty to drop the claim.')
    fact_ids: list[str]


class Review(Audit):
    repairs: list[Repair] = Field(default_factory=list)


WRITE = Step('draft_apply_card', Materials,
    'Write the body of a 170–280 word letter, aiming for 190–230 words. We add the greeting and signature. '
    'Opening: name the exact role and company, and give a concrete reason for interest grounded in one '
    'piece of work from the posting. In one or two evidence paragraphs, connect two or three distinct needs '
    'from the posting to examples supported by the cited facts. Describe what the applicant did and how '
    'it would apply here, paraphrased in everyday language. Never add settings, industries, clients or '
    'qualifiers not in the cited fact. Do not recite or copy resume bullets. '
    'Finish with a brief conversational close. Avoid clichés, buzzwords, thrilled, distinctive posting '
    'voice words and any five-word lift from the posting. Omit the letter if the posting requires personal '
    'writing or prohibits it. Return a response for each listed field ID when supported. For each motivation '
    'question, including optional ones, write two or three sentences: identify a specific part of the posted '
    'work, then relate it to one cited example. Describe interest prospectively. Never invent personal history. '
    'Cite each factual claim about the applicant, including claims in the opening and close. ' + STYLE,
    None, 2400, 'structured_writing', 'CAREER_COVER_MODEL')
GROUNDING = (
    'List the indices of fully supported original units. Each candidate claim must follow from its cited facts. '
    'Check every clause separately, including actors, scope, causality, tools and numbers. Keep the bound and unit '
    'when paraphrasing a number. Employer claims must follow from the posting. '
    'Allow prospective interest and hypothetical decisions. Check the requested length and format. '
    'Allow a proposed motivation grounded in the posted work and cited experience. Reject invented history, '
    'contradictions and answers that do not address every requested part of the question. '
    'A project recovery example does not answer a teaching prompt unless the evidence names what the applicant '
    'taught and gives a concrete sign that the learner understood, when requested. Respect requested counts of '
    'examples. A company-knowledge and fit question needs both a posting-supported company description and a '
    'candidate example. Verify any relative ordering of events from the specific cited facts. '
    'Reject implicit lessons, habits, frequency or preferences. Preserve what each adjective modifies. '
    'For the opening, check that the reason for '
    'interest is specific to the posted work. Evidence paragraphs should connect evidence to that work. '
    'An answer can say the applicant would like to do a specific part of the posted work without evidence '
    'of a past preference. Approve clear forward-looking interest and do not demand biographical evidence for it. '
    'A values answer may paraphrase an explicit employer principle without presenting it as an official name. '
    'Accept a named company value when employer evidence verifies the name and the example shows why it fits. '
    'Reject implicit claims of having done the same work when the example is only comparable. Check each detail '
    'including words like recent and a past employer name. Those need explicit support from a cited fact. '
    'Do not require a citation for greetings, offers to discuss the work, or simple expressions of thanks.')
AUDIT = Step('check_apply_card', Review, GROUNDING +
    ' For each rejected unit, including each supplied local issue, give its reason and repair only that unit. '
    'Keep strong sentences and edit just the faulty clause or citation. Fix the subject and scope using the '
    'exact cited words. Keep purpose separate from outcome. A deadline met does not verify later events. '
    'When asked for the hardest or most impressive example, a concrete example can stand on its own '
    'without a claim about personal ranking. Remove unverifiable rankings in repairs. '
    'Return an empty replacement if the evidence cannot answer the question as asked. An adjacent example does '
    'not satisfy a requested tool, experience, or timeframe that has no evidence. '
    'Only flag copied text identified by local_issue. Paraphrase that passage. Keep repairs grounded in one '
    'short, precise example and use conditional language for plans. Preserve requested length and detail. '
    'Neither a denial nor a different job answers a question about specific past work without evidence. '
    'Keep answers in first person and respect the requested length and format. For motivation, explain '
    'why a specific part of this work matters in light of a cited experience. Avoid stock openings or a '
    'pasted resume bullet. In a motivation repair keep only one short documented action from a single fact. '
    'Spend the remaining words on why the work matters and how you would approach a concrete tradeoff. '
    'Use first-person conditional language, avoiding assertions about how things currently work. '
    'Retain the concrete opening. Do not replace it with a job summary. Use IF for hypotheticals. '
    'Never mention the posting. For motivation include just one short clause of autobiography copied from '
    'a single cited fact. No employment dates, title, lessons, patterns, comparisons or unverified denials. '
    'Do not invent a pattern from a single incident. Preserve requested length. Do not rewrite passing units.', None, 2400,
    'writing_review', 'CAREER_COVER_MODEL')
RECHECK = Step('recheck_apply_card', Audit, GROUNDING +
    ' Inspect each personal claim against only the fact_ids for that answer. Veto even one invented detail. '
    'Check what was done and by whom, numbers, dates and any implied outcomes. Separate proposals from '
    'claims of prior experience. Reject boilerplate that could apply to any company.',
    None, 400, 'writing_review', 'CAREER_COVER_MODEL')


RECHECK_ANSWERS = Step('recheck_apply_card', Audit,
    'Verify each claim skeptically. A skill is not use on the job. A duty is not a project or an accomplishment. '
    'Speaking in a meeting is not leading it. Check the noun modified by each qualifier. A goal is not a result. '
    'Reject ungrounded historical opinions or preferences. Allow prospective first-person interest. '
    'Return supported_indices for answers that address the question directly and honestly. Use each unit’s '
    'index. Verify every biographical detail against that unit’s fact_ids, including scope, numbers, ownership '
    'and implied results. Verify statements about the employer against the posting. Reject irrelevant examples, '
    'invented details, stock praise, copied wording and missed instructions. Comparable experience is valid for '
    'motivation, never as a substitute for specific experience the question requires. A motivation answer should '
    'explain why this work matters to the candidate. Allow hypothetical examples, opinions, open questions, '
    'and proposals without evidence unless they assert something factual. Reject unsupported lessons, habits, '
    'frequency and preferences. Check adjective scope and ensure numbers from separate projects stay separate.',
    None, 400, 'writing_review', 'CAREER_COVER_MODEL')


CLAIM_POSTING_LIMIT = 4000
DENIAL = re.compile(
    r"\bi (?:(?:have no|do not have|don['’]t have|lack) (?:\w+ ){0,3}experience"
    r"|(?:have never|have not|haven['’]t|never) (?:yet |previously )?"
    r"(?:worked|used|been|served|held|sold|built|managed|led|had|done|implemented|deployed))\b", re.I)
TEACHING_RESULT = re.compile(r'\b(?:teach|taught|train|coach|mentor)\w*\b.*\b(?:click\w*|underst\w*|learn\w*)\b', re.I)
TEACHING = re.compile(r'\b(?:taught|trained|coached|mentored|showed .+ how|walked .+ through)\b', re.I)
ORDERING = re.compile(r'\b(?:earlier|previously|subsequently|before that|before joining|after leaving|later in my career)\b', re.I)
AI_TOOLS_QUESTION = re.compile(r'\b(?:what|which) (?:generative )?ai (?:development )?tools\b', re.I)
AI_USE = re.compile(
    r"\b(?:you (?:use|used|have used)|you['’]ve used|(?:built|automated|created|developed) (?:with|using)) "
    r"(?:(?:generative|an?) )?ai\b(?! (?:or|and/or) )", re.I)
AI_TOOL = re.compile(
    r'\b(?:chatgpt|codex|claude|copilot|gemini|cursor|gpt[ -]\d|openai|anthropic|'
    r'(?:generative ai|large language model|llm)(?:-powered)?)\b', re.I)


AI_EVIDENCE = re.compile(AI_TOOL.pattern + r'|\bai\b', re.I)
DURATION = re.compile(r'\b(\d+)[ -](day|week|month|year)s?\b', re.I)
PROJECT_NAME = re.compile(r'\b[A-Z][\w-]+(?: [A-Z][\w-]+)+\b')


PERSONAL = re.compile(
    r"\b(?:i (?:like|love|enjoy|enjoyed|realized|noticed|know (?:firsthand|how much|what it)|learned (?:how much|that|why))"
    r"|i(?:['’]ve| have) (?:learned that|seen|found that)|(?:showed|taught) me"
    r"|i look forward to|i[’']m still learning|stands out most|my (?:favorite|favourite|proudest)|i['’]m used to|i(?:['’]ve| have) never)\b", re.I)


def without_citation_markers(text, aliases):
    def strip_marker(match):
        return '' if set(re.findall(r'F\d+', match[0])) <= aliases else match[0]

    return re.sub(r' +(?:\(F\d+(?:, *F\d+)*\)|\[F\d+(?:, *F\d+)*\])(?=[.,!?]|$)', strip_marker, text)


AUTHORSHIP = 'Describe the exact action in the source without claiming authorship.'
PROJECT_SCOPE = 'Keep the duration and the description of the project together exactly as cited.'


def project_issue(text, quotes):
    if quotes and re.search(r"\b(?:i|we) (?:also |personally )?(?:built|created|invented|designed|developed)\b", text, re.I):
        if not any(re.search(r'\b(?:built|created|invented|designed|developed|authored|wrote|constructed|implemented)\b',
                             q, re.I) for q in quotes):
            return AUTHORSHIP
    for match in re.finditer(r'\b(\d+)[ -](day|week|month|year) (\w+) (\w+)(?: (\w+))?', text.casefold()):
        count, unit, modifier, noun, following = match.groups()
        pattern = rf'\b{count}[ -]{unit} (\w+) (\w+)'
        descriptions = [m.groups() for quote in quotes for m in re.finditer(pattern, quote.casefold())]
        if (modifier, noun) in descriptions:
            continue
        if any(end == noun or (first, end) == (noun, following) for first, end in descriptions):
            return PROJECT_SCOPE
    return ''


def narrative_issue(question, text, quotes):
    if (re.search(r'\b(?:nobody asked|unprompted|own initiative)\b', question, re.I)
            and any(re.search(r'\b(?:brought in|assigned to|asked to)\b', quote, re.I) for quote in quotes)):
        return 'Choose a self-directed project instead of work you were assigned.'
    if AI_USE.search(question) and not re.search(
            r'\b(?:automation or (?:generative )?ai|(?:would|could|will) you (?:use|build))\b', question, re.I):
        if not AI_EVIDENCE.search(text) or not any(AI_EVIDENCE.search(q) for q in quotes):
            return 'Describe a documented use of AI. Automation alone does not establish AI use.'
    if re.search(r"\b(?:this|that|the|these|those) (?:\w+ ){0,3}(?:is|are|feels?) familiar\b", text, re.I):
        return 'Do not imply prior experience with the same situation.'
    if re.search(r"\b(?:i['’]ve done most|usually (?:gets?|happens?|costs?|takes?))\b", text, re.I):
        return 'Avoid ranking frequency and generalizing beyond this example. State a specific, conditional case.'
    if re.search(r"\bat (?:freelance|self[- ]employed)\b", text, re.I):
        return 'Describe the work arrangement in plain language. Name a client only if documented.'
    if re.search(r"\b(?i:when i joined) [A-Z]", text) and not any(re.search(r'\bjoined\b', q, re.I) for q in quotes):
        return 'Describe when the work happened without inferring when the applicant joined.'
    if re.search(r'\bI (?:also |have |have also )?(?:used|trained|built|developed) (?:multiple )?AI '
                 r'(?:agents|models|tools)\b', text, re.I):
        mentions = re.findall(r'\bAI (?:agent|model|tool)s?\b', ' '.join(quotes), re.I)
        if len(mentions) == 1 and not mentions[0].lower().endswith('s'):
            return 'Describe one documented AI example without implying several.'
    if DENIAL.search(text) and not any(DENIAL.search(q) for q in quotes):
        return 'The cited facts do not confirm a lack of experience. Omit unsupported answers.'
    if re.search(r'\b(?:favou?rite|proudest|most proud)\b', question, re.I) and not any(
            re.search(r'\b(?:favou?rite|proud|proudest)\b', q, re.I) for q in quotes):
        if not re.search(r"\b(?:example|highlight|worth mentioning|one project|one accomplishment)\b", text, re.I):
            return 'Introduce one example explicitly without claiming a personal ranking.'
    if re.search(r'\blik(?:e|ed|es) and dislik(?:e|ed|es)\b', question, re.I):
        if not all(any(re.search(pattern, q, re.I) for q in quotes) for pattern in (
                r'\b(?:like|liked|enjoyed|appreciated)\b', r"\b(?:disliked?|didn.t like|did not enjoy|frustrated)\b")):
            return 'The applicant needs to describe what they liked and disliked.'
    for sentence in sentence_texts(text):
        if PERSONAL.search(sentence):
            if not any(sentence.strip(' .').casefold() in q.casefold() for q in quotes):
                return 'Remove inferred preferences, habits or lessons. Describe what you would look forward to.'
    if issue := project_issue(text, quotes):
        return issue
    timelines = [set(DURATION.findall(q.lower())) for q in quotes]
    if sum(bool(t) for t in timelines) > 1:
        for sentence in sentence_texts(text):
            durations = set(DURATION.findall(sentence.lower()))
            if (len(durations) > 1 and durations <= set.union(*timelines)
                    and not any(durations <= t for t in timelines)):
                return 'These durations belong to separate examples. Describe each project separately.'
            for duration in durations:
                for name in PROJECT_NAME.findall(sentence):
                    named = [t for q, t in zip(quotes, timelines) if t and name in q]
                    if named and not any(duration in t for t in named) and any(duration in t for t in timelines):
                        return 'Keep each project name and duration together. Describe one documented event.'
    return ''


UNSOURCED_HISTORY = re.compile(
    r"\b(?:i|we) (?:also |personally )?(?:(?!need\b|speed\b)[a-z]+ed|led|built|ran|made|wrote|saw|had|found|did|took)"
    r"\b|\bi(?:['’]ve| have) (?:[a-z]+ed|been|done|built|led|seen)\b|\bmy (?:previous|current|last) (?:role|job)\b", re.I)


def stakeholder_issue(text, quotes, posting):
    prior = set(re.findall(r'\w+', ' '.join(quotes).casefold()))
    current = set(re.findall(r'\w+', posting.casefold()))
    for line in sentence_texts(text):
        if not re.search(r"\b(?:would|will|if I|I['’]d)\b", line, re.I):
            continue
        groups = re.finditer(r'\b(\w+(?:, \w+)*,? and \w+) (?:stakeholders|departments|teams)\b', line, re.I)
        for group in groups:
            terms = set(re.findall(r'\w+', group[1].casefold())) - {'and'}
            if terms & {'the', 'if', 'our', 'your', 'their', 'its', 'all'}:
                continue
            if (terms & prior) - current:
                return 'Do not assume the same stakeholder groups are involved in this role.'
    return ''


def assumed_frequency(line, posting):
    return (re.search(r'\b(?:often|rarely|usually|typically|routinely|frequently)\b', line, re.I)
            and not re.search(r'\b(?:if|how often|whether|might|could)\b', line, re.I)
            and line.strip(' .').casefold() not in posting.casefold())


def motivation_issue(text, quotes, posting):
    """A proposed next step can still contain a factual premise about either side."""
    if match := re.search(
            r'\b(?:(?:faster|slower|better|worse|more|less) than (?:most|other|all) \w+'
            r'|(?:thousands|millions|billions) of (?:people|users|customers|clients)'
            r'|(?:the )?(?:whole|entire) (?:business|company|product|platform) (?:exists|depends|relies)'
            r'|(?:would|could|will) finally \w+)\b', text, re.I):
        if match[0].casefold() not in posting.casefold():
            return 'Avoid unsourced market comparisons, scale or implied shortcomings.'
    for line in sentence_texts(text):
        if (line.strip(' .').casefold() not in posting.casefold()
                and not re.search(r'\b(?:if|whether|suppose|imagine)\b', line, re.I)):
            if re.search(r'\b(?:all|every) (?:other )?(?:teams?|departments?|customers?|clients?|users?) '
                         r'(?:rel(?:y|ies)|depend|use|need|want|expect|have|has)\w*\b', line, re.I):
                return 'Limit the claim to the groups identified by the employer.'
            if re.search(r"\bthey(?:['’]ve| have| (?:don['’]t|do not) have)\b", line, re.I):
                return 'Do not infer third-party history or resources.'
        if re.search(r"\b(?:their|(?:partner|client|customer)['’]s) (?:executive|leader|director|manager)['’]s "
                     r"(?:calendar|travel|expenses|schedule|inbox)\b", line, re.I):
            return 'Keep the proposed work within the reporting relationship in the posting.'
        if assumed_frequency(line, posting):
            return 'Describe a possible case without assuming how frequently it happens.'
        if (re.search(r'\b(?:is|are|makes? it) (?:easier|harder|cheaper|faster|slower|safer|more costly)\b', line, re.I)
                and not re.search(r'\b(?:if|could|may|might|would)\b', line, re.I)):
            return 'Make the comparison conditional and explain the assumption.'
        if match := re.match(r'I (?:write|build|design|implement|manage|develop|maintain|run|use) '
                             r'(?:\w+ ){1,4}(?:in|with|using) (\w+)', line):
            if not any(match[1].casefold() in q.casefold() and len(q.split()) > 2 for q in quotes):
                return 'A listed skill does not establish a work practice. Describe a future use instead.'
        if re.search(r"\b(?:carry|bring|apply|transfer) (?:that|the) same (?:\w+ )?(?:care|skill|habit|discipline|approach)"
                     r"|\b(?:standard|approach|practice) I(?:['’]ve| have) (?:worked|used|followed)\b", line, re.I):
            return 'Describe the future action without implying that it was part of a previous project.'
        if match := re.search(r'\b(?:who currently \w+ \w+|(?:most|many|all) \w+ (?:never|always) \w+)\b', line, re.I):
            if match[0].casefold() not in posting.casefold():
                return 'Do not assume current behavior. Describe a possible situation without generalizing.'
        if match := re.search(r'\b(?:building|providing|selling|developing) (?:software|tools|products|services) for (\w+)', line, re.I):
            if match[1].casefold().rstrip('s') not in posting.casefold():
                return 'Name only customers or markets that the employer identifies.'
    return ''


def restore_action(text, quotes):
    """Keep both the action and the project chronology within the cited evidence."""
    if quotes and not any(re.search(r'\blater\b', q, re.I) for q in quotes):
        text = re.sub(r'\b([Oo]n a) later (?=(?:[\w-]+ ){0,4}(?:project|assignment|engagement)\b)', r'\1 ', text)

    boundary = r'(?=$|[.,;:]| (?:that|which|for|with|to|in|and|at|on)\b)'

    def original(match):
        obj = re.escape(match[1]) + boundary
        if any(re.search(r'\b(?:built|created|designed|developed) ' + obj, q, re.I) for q in quotes):
            return match[0]
        if any(re.match(r'(?:I )?implemented ' + obj, q, re.I) for q in quotes):
            return 'implemented ' + match[1]
        return match[0]

    action = r'\b(?:built|created|designed) ((?:a|an|the)(?: [\w-]+){1,6}?)'
    return re.sub(action + boundary, original, text)


def restore_bounds(text, quotes):
    # A plus sign includes the boundary. Restore it only for the same measured object.
    def original(match):
        phrase = match[1] + '+ ' + match[2]
        if any(re.search(r'(?<![\d,.])' + re.escape(phrase) + r'\b', q, re.I) for q in quotes):
            return phrase
        return match[0]

    return re.sub(r'\b(?:more than|over) (\d[\d,]*) (\w+)', original, text, flags=re.I)


def length_limits(question):
    question = re.sub(r'\b(?:words?|characters?)(?=\s*(?:per\s+|/\s*)(?:seconds?|min(?:ute)?s?|hours?|days?|weeks?|months?|years?)\b)',
                      '', question, flags=re.I)
    span = re.search(r'\b(between\s+)?(\d[\d,]*)\s*([-–—]|to|and)\s*(\d[\d,]*)\s+words?\b', question, re.I)
    if span and (span[1] or span[3].lower() != 'and'):
        low, high = (int(n.replace(',', '')) for n in (span[2], span[4]))
        if 0 < low <= high:
            yield low, high, 'words'
    limit = re.search(
        r'\b(?:up to|at most|no more than|limit(?:ed)? to|max(?:imum)?(?: of)?)[: ]+(\d[\d,]*) (words?|characters?)\b'
        r'|\b(\d[\d,]*) (words?|characters?) (?:or (?:less|fewer)|max(?:imum)?|limit)\b', question, re.I)
    if limit:
        yield 0, int((limit[1] or limit[3]).replace(',', '')), (limit[2] or limit[4]).lower()


def length_issue(question, text):
    for low, high, unit in length_limits(question):
        count = len(text) if unit.startswith('character') else len(text.split())
        if not low <= count <= high:
            note = (f'This draft has {count} words. Aim for {low}–{high} words.' if low
                    else f'Keep the answer within {high} {unit}.')
            return max(low - count, count - high), note


def answer_claim_issues(call, rows, posting, evidence, selected, motivations, repairable):
    facts = {f['id']: dict(evidence[f['id']], key=f.get('key', ''), value=evidence[f['id']]['quote']) for f in selected}
    facts['posting'] = posting_fact({**posting, 'description': posting['description'][:CLAIM_POSTING_LIMIT]})
    originals = {f['id']: f['quote'].strip() for f in selected if f.get('key', '').startswith('experience.')}
    sentences = {}
    for row in rows:
        for index, sentence in enumerate(sentence_texts(' '.join(row['text'].split()))):
            # The posting audit checks a prospective opening against the role. The
            # claim checker checks the candidate's factual example and mixed claims.
            opening = re.match(r"i (?:want|would like) to |i['’]d like to ", sentence, re.I)
            if (index == 0 and row['target'] in motivations and opening
                    and not re.search(r'\b(?:i|my|me)\b', sentence[opening.end():], re.I)):
                continue
            ids = tuple(row['fact_ids'])
            # An entire first-person observation is already grounded. Compare to the
            # untruncated source and still audit the complete answer in context.
            if (index == 1 and row['target'] in motivations and len(ids) == 1
                    and sentence.startswith('I ') and sentence == originals.get(ids[0])
                    and not RISK_LANGUAGE.search(sentence) and not quantities(sentence)):
                continue
            if sentence.strip():
                sentences.setdefault((sentence.strip(), ids), []).append(row['index'])
    units = {i: dict(line=sentence, cited_ids=list(ids), allowed_ids=[*ids, 'posting'])
             for i, (sentence, ids) in enumerate(sentences)}
    targets = list(sentences.items())
    fields = {row['index']: row['target'] for row in rows}
    issues = {}
    for i, checked in check_document(call, units, facts, cover_letter=True).items():
        if checked['verdict'] != 'supported':
            (line, ids), indices = targets[i]
            retry = checked['verdict'] == 'incomplete' or any(
                q.value == source.value and q.head == source.head and q.bound != source.bound
                for q in quantities(line) for fid in ids for source in quantities(evidence[fid]['quote']))
            for index in indices:
                if retry:
                    repairable.add(fields[index])
                issues[index] = (checked['reason'] or 'A claim could not be verified against the cited evidence.')[:500]
    return issues


def prohibits_writing(description, questions):
    return re.search(
            r"\b(?:don.t|do not|must not|please avoid|refrain from) (?:use|using) "
            r"(?:generative )?(?:ai|chatgpt|llms?)\b"
            r"|\b(?:no|do not (?:use|submit)) (?:generative )?ai[- ](?:generated|written|assisted) (?:application|answer|response)s?\b"
            r"|\b(?:application|answer|response)s?\b.{0,100}\b(?:must be your own work|without (?:generative )?ai)\b",
            ' '.join([description, *questions]), re.I)


REVISION = (
    'Use one plainly stated action from one cited fact. Keep each claim in its own sentence. '
    'Omit optional numbers. Keep required quantities, units and bounds exactly as documented. '
    'Leave the answer empty if the facts do not support the requested experience. '
    'For motivation, new interest is fine. Start with one specific part of this employer’s work and why '
    'you want to do it. Explain a practical decision you would make, using conditional language. '
    'Respect the requested length.')


def write_materials(call, job, facts, questions, applicant_name='', *, include_letter=True, voice_sample='',
                    motivation_ids=(), cache=None, examples=None):
    posting = posting_context(job)
    description, flagged = clean_posting(posting['description'])
    posting['description'] = description[:7500]
    safe_questions = {}
    for field in questions:
        label, suspicious = clean_posting(' '.join((field.label, field.description)).strip())
        if not suspicious:
            safe_questions[field.id] = label[:1200]
    if not include_letter and not safe_questions:
        return '', {}, [], []
    if flagged or job.get('posting_flag') or not facts or prohibits_writing(description, safe_questions.values()):
        return '', {}, [], ['Writing needs review because posting or profile evidence is unavailable or flagged.']

    examples = examples or {}

    repairable = set()

    def batch(labels, source, text, *, revision=False):
        return _write_batch(call, job, facts, questions, applicant_name, include_letter, voice_sample,
                            motivation_ids, source, text, labels, {k: examples[k] for k in labels if k in examples},
                            repairable, revision)

    if include_letter:
        return batch(safe_questions, posting, description)

    resolved = profile_prose(posting, facts, safe_questions) if call is None else {}
    pending = {k: v for k, v in safe_questions.items() if k not in resolved}
    citations = []
    batch_key = None
    if call is not None and cache and pending:
        store, scope = cache
        groups = {}
        config = settings(store.app_path.parent)
        models = [config[key] for key in ('CAREER_MODEL_PROVIDER', 'CAREER_COVER_MODEL', 'CAREER_CHECK_MODEL',
                                           'CAREER_RECHECK_MODEL', 'CAREER_OPENAI_MODEL', 'CAREER_GEMINI_MODEL')]
        inputs = ['actions-v3', facts, voice_sample, models, WRITE_ANSWERS.prompt, EDIT.prompt, VERIFY.prompt,
                  DAILY.prompt, INTEREST.prompt, BRIEF.prompt, POLISH.prompt, CHECK_INTEREST.prompt,
                  REVISION, AUDIT.prompt, RECHECK_ANSWERS.prompt]
        profile = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        for field in questions:
            if field.id in pending and field.id not in motivation_ids and reusable_question(field):
                label = ' '.join(field.label.split()).rstrip('?. ').casefold()
                voice = json.dumps(examples[field.id]) if field.id in examples else ''
                key = hashlib.sha256(f'{profile}:{field.type}:{label}{voice}'.encode()).hexdigest()
                groups.setdefault(key, []).append(field.id)
                del pending[field.id]
        misses = {}
        for key, targets in groups.items():
            saved = store.get(scope, 'experience_draft_v1', key)
            if saved:
                resolved[targets[0]] = Answer.model_validate(saved['answer'])
            else:
                misses[targets[0]] = safe_questions[targets[0]]
        if misses:
            _, proposals, refs, _ = batch(misses, {'description': ''}, '')
            resolved.update(proposals)
            citations.extend(row for row in refs if row['target'] not in proposals)
        for key, (first, *duplicates) in groups.items():
            if first in resolved:
                if first in misses:
                    store.put(scope, 'experience_draft_v1', key, {'answer': resolved[first].model_dump()})
                for target in duplicates:
                    resolved[target] = resolved[first].model_copy(deep=True)
        if pending:
            inputs = [profile, date.today().isoformat(), posting, description, job.get('url'),
                      list(pending.items()), sorted(motivation_ids), examples]
            batch_key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
            if saved := store.get(scope, 'application_essays', batch_key):
                resolved.update({k: Answer.model_validate(a) for k, a in saved['answers'].items()})
                pending.clear()

    answers = {}
    for target, answer in resolved.items():
        if answer.value:
            answers[target] = answer
        citations.append(dict(target=target, text=answer.value or '', fact_ids=[f['id'] for f in answer.evidence],
                              review_issue='' if answer.value else answer.reason))
    if pending and call is not None:
        _, proposals, refs, _ = batch(pending, posting, description)
        retry = {row['target']: pending[row['target']] for row in refs
                 if row['target'] in repairable and row['review_issue']}
        if retry:
            try:
                _, revised, checked, _ = batch(retry, posting, description, revision=True)
            except (ProviderLimit, BudgetStop):
                raise
            except Exception:
                if not proposals and not answers:
                    raise
            else:
                proposals.update(revised)
                refs = [r for r in refs if r['target'] not in revised] + [r for r in checked if r['target'] in revised]
        if batch_key and proposals.keys() == pending.keys():
            store.put(scope, 'application_essays', batch_key,
                      {'answers': {k: a.model_dump() for k, a in proposals.items()}})
        answers.update(proposals)
        citations.extend(refs)
    return '', answers, citations, []


def reusable_question(field):
    return (not field.description and not field.section and not field.options and not field.survey
            and question_category(field.label) == 'qualification'
            and re.fullmatch(r'(?:(?:describe|tell us about) your (?:experience|background|skills|work)'
                             r'|share an example of|tell us about a time) [\w +#-]{3,120}[?.]?',
                             field.label.strip(), re.I)
            and not re.search(r'\b(?:would|our|us at|here|this|above|previous|role|position|company|recent|last|'
                              r'current|today|now|if|why|requirements?|job|years?|months?|most impactful)\b',
                              field.label, re.I))


def _write_batch(call, job, facts, questions, applicant_name, include_letter, voice_sample,
                 motivation_ids, posting, description, safe_questions, examples, repairable, revision):
    answers, citations = {}, []
    # Only a truncated claim-check prompt needs extra excerpts from the full posting.
    if not include_letter and len(description) > CLAIM_POSTING_LIMIT:
        _, brief = apply_posting_details({**job, 'description': description})
        posting['brief'] = {key: brief[key] for key in ('company_about', 'role_overview', 'duties', 'required', 'preferred')
                            if brief.get(key)}
    selected = facts
    if include_letter or len(facts) > 100:
        terms = set(re.findall(r'[a-z]{4,}', (description + ' ' + ' '.join(safe_questions.values())).lower()))
        def relevance(fact):
            return len(terms.intersection(re.findall(r'[a-z]{4,}', str(fact['quote']).lower())))
        selected = sorted(facts, key=relevance, reverse=True)[:24 if include_letter else 80]
    if not include_letter:
        roles = {f['key'].rsplit('.', 1)[0] for f in selected if f.get('key', '').endswith(('.bullet', '.title'))}
        dates = {f['id']: f for f in facts if f.get('key', '').startswith('experience.')
                 and f['key'].endswith(('.start', '.end'))}
        selected = [f for f in selected if f['id'] not in dates]
        selected.extend(f for f in dates.values() if f['key'].rsplit('.', 1)[0] in roles)
    ai_retry = revision and all(AI_USE.search(q) for q in safe_questions.values())
    if ai_retry:
        selected = [f for f in selected if AI_EVIDENCE.search(f['quote'])] or selected
    original_ids = {}
    if not include_letter:
        taken = {f['id'] for f in selected}
        for index, fact in enumerate(selected):
            alias = f'F{index + 1}'
            if len(fact['id']) > 12 and alias not in taken:
                original_ids[alias] = fact['id']
                selected[index] = dict(fact, id=alias)
    keys = ('id', 'source_kind', 'source_ref') if include_letter else ('id', 'key', 'source_kind', 'source_ref')
    evidence = {f['id']: {**{key: f[key] for key in keys if key in f},
                         'quote': ' '.join(f['quote'].split())[:600]} for f in selected}
    motivations = {f.id for f in questions if f.id in safe_questions and (
        f.id in motivation_ids or question_category(f.label) == 'motivation')}
    prompt_facts = [{k: f[k] for k in ('id', 'key', 'quote') if k in f} for f in evidence.values()]
    context = dict(posting=posting, questions=safe_questions, motivation_ids=sorted(motivations),
                   facts=prompt_facts)
    prospective = revision and motivations == set(safe_questions) and not any(
        re.search(r'\b(?:fit|qualified|your (?:experience|background)|know about|what have you)\b', label, re.I)
        for label in safe_questions.values())
    if revision:
        context['revision'] = 'Write a new answer.' if prospective else REVISION
    if revision and motivations and not prospective:
        context['revision'] = (
            'Address every part. Describe the actual company product or service from the posting in one '
            'sentence. Then give one directly relevant action from a single fact. Say what you would do '
            'in this job. No claims about the employer’s customers beyond what the posting says.')
    if ai_retry:
        context['revision'] = (
            'Describe ONE exact use of AI in the cited evidence. Give the specific problem, action and '
            'documented result in three short sentences. Never add technical steps or verification details. '
            'An agent trained for a task is not a model you built. Omit employer names, dates and numbers '
            'unless requested. No separate projects, hypothetical improvements or closing pitch.')
    if include_letter:
        draft = WRITE.run(call, context)
    else:
        brief = posting.get('brief', {})
        if brief.get('duties'):
            context['posting'] = {**posting, 'description': posting['description'][:1800].rsplit(' ', 1)[0]}
        writer = INTEREST if prospective else WRITE_ANSWERS
        if prospective and all(re.search(
                r'\b(?:what (?:motivates|drives|energizes) you|look forward to|gets you (?:up|out of bed))\b',
                label, re.I) for label in safe_questions.values()):
            writer = DAILY
        draft = Materials(paragraphs=[], responses=writer.run(
            call, {**context, 'field_order': list(safe_questions), 'voice_sample': voice_sample,
                   **({'voice_examples': examples} if examples else {})}, retry_invalid=True).responses)
        if not revision:
            edit_answers(call, draft, context)
    units = [(i, s) for i, p in enumerate(draft.paragraphs) for s in p.sentences]
    units += list({r.field_id: r.answer for r in draft.responses if r.field_id in safe_questions}.items())
    company, title = posting.get('company',''), posting.get('title','')
    def without_names(text):
        for name in (title, company):
            if name:
                text = re.sub(re.escape(name), ' ', text, flags=re.I)
        return text
    phrase_size = 5 if include_letter else 12
    overlap = grams(without_names(description), phrase_size)
    def local_issue(target, text, ids):
        if not text:
            return 'No answer was drafted.'
        if target in examples and '…' in text:
            return 'Replace the voice sample placeholders with supported wording.'
        if plans_only and re.search(
                r"\b(?:have|has|had) (?:never|always)\b|\b(?:many|most|few) [\w-]+ (?:have|had|lack|need)\b", text, re.I):
            return 'Frame customer history and constraints as possibilities.'
        if plans_only and re.search(r"\b(?:can['’]t|cannot|can not) (?:hire|afford|pay|spend|invest|staff|fund)\b", text, re.I):
            return 'Do not assume a customer’s budget or staffing constraints.'
        if plans_only and UNSOURCED_HISTORY.search(text):
            return 'A proposal cannot introduce uncited personal history.'
        if (isinstance(target, str) and not ids and not plans_only) or set(ids) - evidence.keys():
            return 'Missing or unknown profile citation.'
        if isinstance(target, str) and (issue := length_issue(safe_questions[target], text)):
            return issue[1]
        if include_letter and target in motivations and not re.search(
                r'\b\d+\s*(?:[-–]\s*\d+\s*)?(?:sentences?|paragraphs?|words?|characters?)\b'
                r'|\b(?:one|two|three|four|five|six|several) (?:sentences?|paragraphs?)\b',
                safe_questions.get(target, ''), re.I):
            if not 2 <= len(list(sentence_texts(text))) <= 3:
                return 'Use two to three sentences.'
        if copied := grams(without_names(text), phrase_size) & overlap:
            return f"Paraphrase this passage copied from the posting: {' '.join(min(copied))}."
        if not include_letter:
            question = safe_questions.get(target, '')
            quoted = [evidence[k]['quote'] for k in ids]
            if re.search(r"\b(?:the|your) (?:job )?(?:posting|job description)\b", text, re.I):
                return 'Speak to the hiring manager directly without referring to the job description.'
            if issue := stakeholder_issue(text, quoted, description):
                return issue
            if target in motivations and (issue := motivation_issue(text, quoted, description)):
                return issue
            if issue := narrative_issue(question, text, quoted):
                if issue == PROJECT_SCOPE:
                    repairable.add(target)
                return issue
            if market := re.search(r'\b(?:selling|sales) (?:in)?to (?:the )?([^.,?!\n]+)', question, re.I):
                terms = {w.rstrip('s') for w in re.findall(r'\w+', market[1].casefold())
                         if w not in ('and', 'or', 'a', 'an', 'the', 'clients', 'customers', 'market', 'sector')}
                cited = {w.rstrip('s') for w in re.findall(r'\w+', ' '.join(quoted).casefold())}
                if terms and not terms.intersection(cited):
                    return 'The cited experience does not identify this customer market.'
            if TEACHING_RESULT.search(question) and not any(TEACHING.search(q) for q in quoted):
                return 'The cited facts do not describe what the applicant taught a learner.'
            if AI_TOOLS_QUESTION.search(question) and not any(AI_TOOL.search(q) for q in quoted):
                return 'The cited work does not identify an AI tool the applicant used.'
            if re.search(r'\bsaas products?\b.*\b(?:implemented|deployed)\b', question, re.I) and not any(
                    re.search(r'\b(?:saas|software as a service)\b', quote, re.I) for quote in quoted):
                return 'The cited implementations do not establish that these products were SaaS.'
            if re.search(r'\bi brought in during\b', text, re.I):
                return 'Describe when the applicant was brought in with a complete sentence.'
            if recurring := re.search(
                    r"\bi (?:keep (?:seeing|running into|encountering|coming (?:back|across)|returning to)|"
                    r"(?:have )?(?:often|regularly|repeatedly) (?:saw|seen|found|faced|encountered))\b", text, re.I):
                if not any(recurring[0].casefold() in q.casefold() for q in quoted):
                    return 'One example cannot establish a pattern. Describe the specific event instead.'
            if ORDERING.search(text) and not any(ORDERING.search(q) for q in quoted):
                role_dates = {evidence[k].get('key', '').rsplit('.', 1)[0] for k in ids
                              if evidence[k].get('key', '').endswith(('.start', '.end'))}
                if len(role_dates) < 2:
                    return 'The cited facts do not establish the order of the examples.'
            if re.search(r"\b(?:supplied (?:facts|materials)|materials i have|i can.t speak to)\b", text, re.I):
                return 'Answer the question directly using the posting and facts, or omit the answer.'
            if target in motivations and re.search(
                    r"\bi(?:['’]ve| have) (?:already )?done (?:that|this|the same)\b", text, re.I):
                return 'State the documented example directly without implying that you have done the same work.'
        if re.search(r'\b(?:passionate|thrilled|i am writing to express|excited to leverage|leverage|synergy)\b', text, re.I):
            return 'Replace the stock wording.'
        try:
            check_numbers(text, [*(evidence[k] for k in ids), {'quote': ' '.join((description, company, title))}],
                          normalize_counts=True)
        except ValueError:
            return 'A number could not be traced to the cited facts or posting.'
        return ''

    rows = []
    employer_text = ' '.join((description, company, title))
    def grounded(target, text, ids):
        if not isinstance(target, int):
            if AI_USE.search(safe_questions[target]) and re.search(
                    r'\b(?:link|url)\b.*\b(?:optional|if (?:possible|you can|available))\b', safe_questions[target], re.I):
                # An organization homepage is not evidence of the tool itself.
                text = re.sub(r'\s+Link: *(?:https?://)?[\w.-]+\.\w+/?\s*$', '', text, flags=re.I)
            if target in motivations:
                # Drop an unsupported extra example before auditing the remaining answer.
                sentences = list(sentence_texts(text))
                if len(sentences) >= 4 and not ids:
                    for line in sentences:
                        if assumed_frequency(line, description):
                            text = text.replace(line, '').strip()
                    text = re.sub(r'(?<=\s) +', '', text)
                if len(sentences) >= 3 and re.match(r"I (?:have )?also\b", sentences[-1], re.I):
                    quotes = [evidence[k]['quote'] for k in ids if k in evidence]
                    if narrative_issue(safe_questions[target], sentences[-1], quotes):
                        text = text.removesuffix(sentences[-1]).rstrip()
            sources = [evidence[k]['quote'] for k in ids if k in evidence]
            text = restore_action(text, sources)
            if revision:
                text = restore_bounds(text, sources)
            return without_citation_markers(text, original_ids.keys() & set(ids))
        return grounded_letter_text(text, [evidence[k]['quote'] for k in ids if k in evidence],
                                    employer_text, draft.paragraphs[target].purpose)
    for target, sentence in units:
        text = grounded(target, sentence.text, sentence.fact_ids)
        if text:
            rows.append(dict(index=len(rows), target=target, text=text, fact_ids=sentence.fact_ids,
                             question=safe_questions.get(target),
                             purpose=draft.paragraphs[target].purpose if isinstance(target, int) else 'answer'))
    expected = motivations if include_letter else set(safe_questions)
    for target in sorted(expected - {row['target'] for row in rows}):
        if target in motivations:
            repairable.add(target)
        rows.append(dict(index=len(rows), target=target, text='', fact_ids=[], question=safe_questions[target],
                         purpose='answer'))
    plans_only = prospective and all(not r['fact_ids'] for r in rows)
    issues = {r['index']: local_issue(r['target'], r['text'], r['fact_ids']) for r in rows}
    if plans_only:
        check_plans(call, draft, context, posting, rows, issues, local_issue)
    elif not include_letter:
        valid = [r for r in rows if not issues[r['index']]]
        issues.update(answer_claim_issues(call, valid, posting, evidence, selected, motivations, repairable))
    drop = set()
    context = dict(posting=posting, facts=prompt_facts)
    # Combine the first audit and targeted rewrite. The third call independently checks only changed units.
    if rows and not plans_only:
        try:
            review = AUDIT.run(call, {**context, 'units':[dict(r, local_issue=issues[r['index']]) for r in rows]})
        except Exception as exc:
            if not include_letter:
                raise
            review = Review(supported_indices=[])
            audit_failure = f'Evidence review unavailable ({type(exc).__name__}).'
        else:
            audit_failure = 'The checker could not support this wording from the cited evidence.'
        for i in issues:
            if i not in review.supported_indices and not issues[i]:
                issues[i] = audit_failure
        changed = []
        for fix in review.repairs:
            if not issues.get(fix.index) or any(r['index'] == fix.index for r in changed):
                continue
            row = rows[fix.index]
            if row['target'] in motivations:
                repairable.add(row['target'])
            if not fix.text:
                issues[fix.index] = fix.reason or issues[fix.index]
                drop.add(fix.index)
                continue
            replacement = grounded(row['target'],fix.text,fix.fact_ids)
            issue = local_issue(row['target'], replacement, fix.fact_ids)
            if not issue:
                changed.append(dict(row, text=replacement, fact_ids=fix.fact_ids))
            issues[fix.index] = issue or fix.reason or issues[fix.index]
        if changed and not include_letter:
            # A motivation rewrite mixes intentions and past work. Check the full
            # response against its own citations so the reviewer sees that distinction.
            factual = [r for r in changed if r['target'] not in motivations]
            repaired_issues = answer_claim_issues(call, factual, posting, evidence, selected, motivations, repairable)
            followups = [r for r in changed if r['index'] not in repaired_issues]
            cited = {key for row in followups for key in row['fact_ids']}
            review_input = dict(posting=posting, facts=[f for f in prompt_facts if f['id'] in cited], units=followups)
            approved = RECHECK_ANSWERS.run(call, review_input).supported_indices if followups else []
            for row in changed:
                i = row['index']
                rows[i] = row
                if i in repaired_issues or i in approved:
                    issues[i] = repaired_issues.get(i, '')
        elif changed:
            try:
                approved = RECHECK.run(call, {**context, 'units':changed}).supported_indices
            except Exception as exc:
                approved = None
                for row in changed:
                    issues[row['index']] = f'Repair review unavailable ({type(exc).__name__}).'
            for row in changed:
                i = row['index']
                rows[i] = row
                if approved is None:
                    continue
                if i in approved:
                    issues[i] = ''
                else:
                    issues[i] = 'Rewritten wording still needs evidence review. ' + issues[i]

    if not include_letter and not plans_only:
        verify_details(call, rows, posting, prompt_facts, issues, repairable)
        if not revision and any(AI_EVIDENCE.search(f['quote']) for f in prompt_facts):
            repairable.update(k for k, label in safe_questions.items() if AI_USE.search(label))

    paragraphs = [[] for _ in draft.paragraphs]
    flags = []
    for row in rows:
        i, target, text = row['index'], row['target'], row['text']
        issue = issues[i]
        refs = [dict(evidence[k], id=original_ids.get(k, k)) for k in row['fact_ids'] if k in evidence]
        if isinstance(target, int):
            omitted = i in drop and any(r['target'] == target and not issues[r['index']] for r in rows)
            if not omitted:
                paragraphs[target].append(text)
            if issue:
                action = 'omitted' if omitted else 'needs review'
                flags.append(f'Cover letter sentence {i+1} {action}. {issue} “{text}”')
        elif not issue or (include_letter and target in motivations):
            if '[' not in text and text.endswith(('.]', '?]', '!]')):
                text = text[:-1]
            reason = issue or ('Proposed interest checked against the posting.' if plans_only
                               else 'Checked against the cited profile facts and posting.')
            if not include_letter and (lines := re.search(r'\b(\d+)\s*[-–]\s*(\d+) lines\b', safe_questions[target], re.I)):
                sentences = list(sentence_texts(text))
                if int(lines[1]) <= len(sentences) <= int(lines[2]) and ' '.join(sentences) == text:
                    text = '\n'.join(sentences)
            answers[target] = Answer(value=text or None, evidence=refs, source='model draft', needs_review=True,
                                     reason='Review this draft. ' + reason)
            if issue:
                flags.append(f'{safe_questions[target]} — {reason}')
        citations.append(dict(target=target, text=text, fact_ids=[r['id'] for r in refs], review_issue=issue))
    if not include_letter:
        return '', answers, citations, flags
    purposes = [p.purpose for p in draft.paragraphs]
    signature = 'Best regards,' + ('\n' + applicant_name if applicant_name else '')
    greeting = f'Dear {company} hiring team,'
    paragraphs = polish_paragraphs(paragraphs, purposes, greeting + ' ' + signature)
    body = '\n\n'.join(' '.join(p) for p in paragraphs if p)
    opening = ' '.join(paragraphs[0]).casefold() if paragraphs else ''
    letter = f'{greeting}\n\n{body}\n\n{signature}' if body.strip() else ''
    has_evidence = any(isinstance(c['target'], int) and purposes[c['target']] == 'evidence' and c['fact_ids']
                       for c in citations)
    if (not company or not title or not all(paragraphs) or not has_evidence
            or purposes not in (['opening','evidence','closing'], ['opening','evidence','evidence','closing'])
            or any(name.casefold() not in opening for name in (company, title))
            or not 170 <= len(letter.split()) <= 280):
        flags.append(f'Cover letter needs review. Check the opening, evidence and close. '
                     f'The draft is {len(letter.split())} words (target 170–280).')
    elif not applicant_name:
        flags.append('Cover letter needs your name in the signature.')
    return letter, answers, citations, flags


def letter_pdf(text):
    """Fit the reviewed text on one US Letter page. Reject edits that would clip."""
    data = BytesIO()
    canvas = Canvas(data, pagesize=(612, 792), invariant=1)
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
