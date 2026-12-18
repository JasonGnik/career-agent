"""Build editable answers from complete, cited work sentences when the writer is offline."""
import re

from .ats_drafting import Answer
from .claim_checker import sentence_texts
from .deck_answers import motivation_question
from .deck_writing import AI_TOOL, AI_TOOLS_QUESTION
from .finder.profile import judge_facts
from .posting_guard import clean_posting
from .profile_prose import VERBS, terms

DUTY = re.compile(r"(?:^|[*\n.]|you(?: will|['’]ll))\s*([a-z]+) +(?:multiple,? (?:concurrent )?)?"
                  r"([\w &/-]{3,55}?)(?=[,.*;\n]| (?:in parallel|varying|with|across|while|to) |$)", re.I)
ACTION = re.compile(r'^(?:Built|Created|Led|Designed|Developed|Implemented|Managed|Maintained|Tested|Wrote|'
                    r'Trained|Brought|Set|Served|Improved|Worked|Coordinated|Analyzed|Used|Resolved) ')
DATA = re.compile(r'\b(?:large data ?sets?|(?:\d{1,3}(?:,\d{3})+|\d{4,}|\d+[KMB])\+? '
                  r'(?:\w+ ){0,2}(?:records|contracts|transactions|rows|entries|orders|requests))\b', re.I)


def examples(rows):
    for fact in judge_facts(rows):
        quote = re.sub(r'^[-•●*] ', '', ' '.join(fact['quote'].split()))
        if '[redacted]' in quote or clean_posting(quote) != (quote, False):
            continue
        lines = []
        for sentence in sentence_texts(quote):
            if sentence.startswith('I '):
                lines.append(sentence)
            elif ACTION.match(sentence) and not sentence.startswith('Brought in '):
                lines.append('I ' + sentence[0].lower() + sentence[1:])
            else:
                break
            if len(lines) == 2:
                break
        text = re.sub(r': (?:https?://)?[\w.-]+\.\w+/?$', '', ' '.join(lines)).rstrip('.')
        if 5 <= len(text.split()) <= 75 and len(text) <= 490:
            yield text + '.', {k: fact[k] for k in ('id', 'key', 'quote')}


def interest(posting, company, text):
    for match in DUTY.finditer(posting):
        verb, obj = match[1].lower(), match[2].strip()
        obj = obj.removeprefix('assigned ')
        obj = re.sub(r'^(\w+) and \w+ (\w+)$', r'\1 \2', obj)
        if (verb in VERBS and len(obj.split()) <= 3 and terms(obj) & terms(text)
                and not re.search(r'\b(?:you|your|our|we|and|without|no|not)\b', obj, re.I)):
            return f"I’d like to {verb} {obj} at {company}."


def opening(field, job, posting, text, relevant):
    q = field.label.lower()
    if AI_TOOLS_QUESTION.search(q):
        return '' if AI_TOOL.search(text) else None
    if re.search(r'\blarge data ?sets?\b', q):
        return '' if DATA.search(text) else None
    if re.search(r'\b(?:company|our) values?\b', q):
        values = clean_posting(field.description)[0]
        if (re.search(r'\b(ownership|accountability)\b', values, re.I)
                and re.search(r'\b(?:took ownership|led|point person|accountability)\b', text, re.I)):
            return 'I would choose ownership.'
        if (re.search(r'\bcollaborat\w*\b', values, re.I)
                and re.search(r'\b(?:collaborat\w*|brought .+ together|worked with)\b', text, re.I)):
            return 'I would pick collaboration.'
        return None
    if re.search(r'\bwhat do you know about\b', q) and 'fit' in q:
        product = re.search(rf"\b{re.escape(job['company'])} (?:offers|builds|provides|creates) "
                            r"[\w -]{2,65}? for ([\w -]{2,45})[,.]", posting, re.I)
        if product and (relevant or interest(posting, job['company'], text)):
            return f"I understand that {job['company']} offers products for {product[1]}."
        return None
    if re.search(r'\b(?:experience aligns?|fit for this role)\b', q):
        return '' if relevant else None
    if motivation_question(field, job['company']) or 'what interests you' in q:
        return interest(posting, job['company'], text)


def review_examples(job, questions, experience):
    posting, flagged = clean_posting(job['description'])
    if flagged or clean_posting(job['company']) != (job['company'], False):
        return {}
    candidates = list(examples(experience))
    drafts = {}
    role = terms(job.get('title') or '')
    for field in questions:
        prompt = terms(field.label)

        def score(row):
            text = row[0]
            words = terms(text)
            return len(role & words), len(prompt & words), len(list(sentence_texts(text)))

        for text, fact in sorted(candidates, key=score, reverse=True):
            start = opening(field, job, posting, text, terms(text) & (role | prompt))
            if start is None:
                continue
            if start and re.search(r'\b1[–-]2 sentences?\b', field.label):
                text = next(sentence_texts(text))
            if start and re.search(r'\b3[–-]4 sentences?\b', field.description) and len(list(sentence_texts(text))) == 1:
                start += ' I’d start by asking the team where the work tends to slow down.'
            drafts[field.id] = Answer(value=' '.join(filter(None, (start, text))), source='profile draft',
                                      reason='Review this example from your profile before using it.', evidence=[fact])
            break
    return drafts
