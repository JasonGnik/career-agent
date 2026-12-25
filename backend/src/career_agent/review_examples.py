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
                    r'Trained|Brought|Set|Served|Improved|Worked|Coordinated|Analyzed|Used|Resolved|Grew|Launched|Founded|Co-founded) ')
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
            yield conversational(text + '.'), {k: fact[k] for k in ('id', 'key', 'quote')}


def conversational(text):
    """Split long résumé clauses while preserving whether the result was a goal or an outcome."""
    text = re.sub(r', so ([A-Z][\w& -]{1,32}) could ', r'. The goal was to help \1 ', text)
    for verb, past in [('solving', 'solved'), ('reducing', 'reduced'), ('removing', 'removed'), ('cutting', 'cut')]:
        text = text.replace(f', {verb} ', f'. That {past} ')
    return text


def interest(posting, company, text):
    for match in DUTY.finditer(posting):
        verb, obj = match[1].lower(), match[2].strip()
        obj = obj.removeprefix('assigned ')
        obj = re.sub(r'^(\w+) and \w+ (\w+)$', r'\1 \2', obj)
        if (verb in VERBS and len(obj.split()) <= 8 and terms(obj) & terms(text)
                and not re.search(r'\b(?:you|your|our|we|and|without|no|not|must|should|will|can|shows?|suggests?|indicates?)\b', obj, re.I)):
            return f"I’d like to {verb} {obj} at {company}."


def example_answer(question, posting, text):
    """Connect one documented action to a proposal. Never turn a goal into a reported outcome."""
    q = question.casefold()
    ai = re.search(r'\b(?:ai|llm|machine learning|agentic|generative ai)\b', text, re.I)
    first = next(sentence_texts(text))
    if 'enterprise systems' in q and re.search(r'\b(?:sharepoint|salesforce|servicenow|sap|workday|oracle)\b', text, re.I):
        return text
    if re.search(r'\b(?:health ?care|health .{1,4}life sciences)\b', q) and 'experience' in q:
        if re.search(r'\b(?:hospitals?|clinical|patient care)\b', text, re.I):
            return text
    if 'biggest challenge' in q and re.search(r'first|days|months', q):
        if ai and re.search(r'\b(?:voice|conversational)\b', posting, re.I):
            if re.search(r'\b(?:book|appointments?)\b', posting, re.I):
                return ("I think the hardest part will be teaching the voice agent when to ask one more question "
                        "before booking, without making callers repeat details they’ve already given.")
            return ("I think the hardest part will be getting the agent to respond quickly without "
                    "cutting people off when they pause to think.")
        if ai and re.search(r'\b(?:ai|agents?)\b', posting, re.I):
            return ("I’d expect the hardest part to be finding the cases where the model "
                    "sounds confident but gets a detail wrong, then building tests that catch those errors.")
    if re.search(r'\b(?:crm|salesforce)\b', q) and 'experience' in q:
        if re.search(r'\b(?:crm|salesforce)\b', text, re.I):
            return first
        if re.search(r'\b(?:customer|client|sales|contact) (?:records?|data|profiles?|accounts?)\b', text, re.I):
            answer = f"My experience is on the customer data side. {first}"
            if 'salesforce' in q:
                answer += " I’d need to learn how your team configures Salesforce."
            return answer
    if ai and re.search(r'\b(?:ai-driven|agentic|ai (?:agent|tool|system)|how has ai)\b', q):
        if 'voice' in q or 'speech' in q:
            return None
        if 'evals' in q and 'production' in q and not re.search(r'\b(?:evals?|evaluat\w+|datasets?)\b', text, re.I):
            return None
        if 'evals' in q:
            return (f"{first} To evaluate that kind of system, I’d set aside a sample for manual review "
                    "and check which errors would actually change a decision.")
        if 'how it decided' in q and 'learned from users' in q and 'users' not in text.casefold():
            return None
        if 'how you evaluated' in q and re.search(r'\b(?:data|records)\b', text, re.I):
            if 'related work' not in q:
                return None
            return (first + " The part I can speak to is training the agent. To test whether it could "
                    "work on its own, I’d have someone label a separate sample, compare the decisions, "
                    "and look for patterns in the mistakes before letting it handle those cases.")
        if 'changed' in q and 'work' in q:
            if 'records' in text.casefold():
                return first + " That frees me up to review ambiguous records and decide which groupings are useful."
            return text
        if 'after' in q and not re.search(r'\b(?:after|users?|saved|reduced|increased|cut|solv\w+|grew)\b', text, re.I):
            return None
        if 'agentic' in q and not re.search(r'\b(?:agents?|agentic|orchestrator)\b', text, re.I):
            return None
        return text
    if 'nobody asked' in q and re.search(r'\b(?:co-founded|founded|started my own|side project)\b', text, re.I):
        return text
    if re.search(r'\b(?:exceptional (?:thing|performance|work)|hardest (?:thing|you)|proud(?:est)?|favou?rite project)\b', q):
        if not re.search(r'\d', text):
            return None
        if 'nobody asked' in q:
            return None
        if re.search(r'\b(?:hospitals?|clinical|patient care)\b', text, re.I):
            return first + " What mattered to me was that the people caring for patients could keep doing their jobs through the change."
        if 'why' in q and 'dashboard' in text:
            return first + " I’m proud of that because it put the numbers where the people making decisions could see them."
        return text
    if re.search(r'\b(?:impactful|built|designed)\b.*\b(?:ui|interface)\b', q) and re.search(
            r'\b(?:dashboards?|ui|interface)\b', text, re.I):
        if 'dashboard' in first.lower() and 'visibility' in first.lower():
            return first + " I wanted people to be able to compare the numbers in one place."
        return first
    if 'interest in ai' in q and ai:
        if re.search(r'\b(?:law|legal)\b', q):
            return (first + " I’m interested in how people check a model’s decisions. "
                    "In law, I’d like to build tools that let a lawyer see exactly which passage "
                    "supports a suggestion and where the model may have missed an exception.")
        return first
    if 'how would you' in q and 'security task' in q and ai:
        return ("I’d start with duplicate alerts. I’d group them by account, device and time, and have AI "
                "summarize what changed. I’d keep the originals and send any new behavior to an analyst. "
                "Before automating that step, I’d replay past incidents to see what the grouping missed.")
    if 'one month' in q and 'learning' in q and ai:
        return (first + " I’d spend the month learning how to test an agent against messy real examples. "
                "I’d want to know exactly when to trust it and when to ask someone to check its work.")


def motivation(company, posting, text):
    first = next(sentence_texts(text))
    if re.search(r'\b(?:healthcare|patients?)\b', posting, re.I) and re.search(
            r'\b(?:hospitals?|clinical staff|patient care)\b', text, re.I):
        if re.search(r'\b(?:billing systems|payer portals|ehr\w*)\b', posting, re.I):
            return (f"{first} What draws me to {company} is the chance to work on the handoffs between systems. "
                    "I’d like to sit with a care team and find one place where better integration could save them a phone call.")
    if re.search(r'\bsupply chain\b', posting, re.I) and re.search(
            r'\b(?:purchas\w*|inventory|warehous\w*|suppl\w*)\b', text, re.I):
        return (f"{first} At {company}, I’d like to go a step further and help someone decide what to order "
                "when demand changes, with enough context to see why the recommendation changed.")
    if re.search(r'\b(?:therapy|mental health)\b', posting, re.I) and re.search(r'\b(?:hospital|clinical|patient)', text, re.I):
        return (f'{first} What interests me about {company} is making it easier to get mental health care. '
                'I’d like to look at where people get stuck between choosing a therapist and keeping their first appointment.')
    if re.search(r'\b(?:inference|model serving)\b', posting, re.I) and re.search(r'\b(?:AI|LLM)\b', text):
        return (f'{first} At {company}, I’d like to work on the point where a model goes from a working demo '
                'to a service people depend on. I’d start by figuring out which slow or failed requests actually '
                'interrupt a customer’s work.')
    if re.search(r'\b(?:physical|climate|environmental) risk\b', posting, re.I) and 'dashboard' in text.lower():
        return (f'{first} I’m interested in how {company} helps people make decisions about physical risk. '
                'I’d like to show users which assumptions change a risk estimate enough to affect their decision.')
    if start := interest(posting, company, text):
        return f'{start} {first}'


def role_interest(job, text):
    title = (job.get('title') or '').strip()
    if title and len(title) <= 90 and clean_posting(title) == (title, False):
        first = next(sentence_texts(text))
        return (f"{first} I’d like to bring that experience to the {title} role at {job['company']}. "
                "I’d start by asking the team which part of the work they most wish they could do differently.")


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


def review_examples(job, questions, experience):
    posting, flagged = clean_posting(job.get('description') or '')
    if flagged or clean_posting(job['company']) != (job['company'], False):
        return {}
    candidates = list(examples(experience))
    drafts = {}
    role = terms(job.get('title') or '')
    topics = terms(posting)
    company = job['company']
    for field in questions:
        prompt = terms(field.label)
        why = motivation_question(field, company)

        def score(row):
            text = row[0]
            words = terms(text)
            if 'hardest' in field.label.casefold():
                pressure = len(re.findall(r'\b(?:hours?|weeks?|months?|deadlines?|issues?|cutover|go-live)\b', text, re.I))
                return pressure, len(prompt & words), len(role & words)
            return len(prompt & words), len(role & words), len(topics & words), len(list(sentence_texts(text)))

        ranked = sorted(candidates, key=score, reverse=True)
        absent = re.search(r'experience (?:using|with) (.+?)\. if none, please (?:type|enter) ["“]?n/a',
                           field.label, re.I)
        if absent and candidates:
            tools = set(re.findall(r'\b[A-Z][A-Za-z0-9+#]+', absent[1])) - {'Solutions', 'Tools'}
            if tools and not any(tool.casefold() in text.casefold() for tool in tools for text, _ in candidates):
                drafts[field.id] = Answer(value='N/A', source='review draft',
                                          reason='No matching work example. Check for experience missing from your résumé.')
                continue
        for text, fact in ranked:
            prose = motivation(company, posting, text) if why else example_answer(field.label, posting, text)
            if prose:
                drafts[field.id] = Answer(value=prose, source='review draft', evidence=[fact],
                                          reason='Check this interpretation of your experience and the posted work.')
                break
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
        if why and field.id not in drafts and ranked:
            text, fact = ranked[0]
            if prose := role_interest(job, text):
                drafts[field.id] = Answer(value=prose, source='review draft', evidence=[fact],
                                          reason='Confirm why this role interests you.')
    return drafts
