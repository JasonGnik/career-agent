"""Pair a posted duty with a whole, attributable work example for review."""
import re

from .ats_drafting import Answer
from .claim_checker import sentence_texts
from .deck_template import grams
from .posting_guard import clean_posting

MOTIVATION = re.compile(
    r'why (?:us|(?:this|our) (?:role|company|position|opportunity)|(?:do you want|are you interested in) '
    r'(?:this|our) (?:role|position|opportunity))[?.!]?', re.I)
EXPERIENCE = re.compile(
    r'(?:describe your experience|what did you do|tell us about your time) '
    r'(?P<topic>[\w+# -]{2,80})[?.!]?', re.I)
ACTION = re.compile(
    r"\byou(?: will|['’]ll) ([a-z]+) ([\w+# -]{2,100}?)(?= and |[,.;!\n]|$)", re.I)
VERBS = set(
    'analyze audit automate build coach collect conduct coordinate create deliver design develop '
    'document evaluate improve implement lead maintain manage mentor monitor organize prepare '
    'prototype reconcile research review schedule support teach test train troubleshoot write'.split())


def terms(text):
    words = re.findall(r'\b[a-z][a-z+#-]{2,}', text.lower())
    return {re.sub(r'(?:ed|s|e)$', '', word) for word in words if word not in {
        'and', 'with', 'the', 'for', 'from', 'about', 'your', 'our', 'using', 'work', 'team', 'new'}}


def observations(facts):
    for fact in facts:
        key = fact.get('key', '')
        if not (key.startswith('experience.') and key.endswith('.bullet')):
            continue
        quote = re.sub(r'^[-•●*] ', '', ' '.join(fact['quote'].split()))
        if (not 4 <= len(quote.split()) <= 32 or len(quote) > 300 or '[redacted]' in quote
                or len(list(sentence_texts(quote))) != 1 or clean_posting(quote) != (quote, False)):
            continue
        if re.match(r'(?:I |As (?:a|an) [\w -]+, I )', quote):
            text = quote
        elif re.match(r'(?:Built|Wrote|Led|Designed|Developed|Created|Implemented|Managed|Maintained|Tested) ', quote):
            text = 'I ' + quote[0].lower() + quote[1:]
        else:
            continue
        yield terms(quote), text.rstrip('.') + '.', fact


def interest(description, examples):
    best, score = None, 0
    phrases = grams(description)
    for match in ACTION.finditer(description):
        verb, obj = match[1].lower(), match[2].strip()
        if (verb not in VERBS or len(obj.split()) > 4 or not obj
                or re.search(r'\b(?:you|your|our|my|we|i|not|no)\b', obj, re.I)
                or obj.split()[-1].lower() in {'a', 'an', 'the', 'with', 'to', 'on', 'of', 'for'}):
            continue
        opening = f'What interests me about this role is {verb.removesuffix("e")}ing {obj}.'
        duty = terms(obj)
        if 'event' in duty:
            duty.update(terms('conference workshop seminar webinar meetup'))
        for tokens, text, fact in examples:
            overlap = len(duty & tokens)
            if overlap > score and not grams(opening + ' ' + text) & phrases:
                best, score = (opening + ' ' + text, fact), overlap
    return best


def profile_prose(posting, facts, questions):
    """Return resolved drafts and explicit abstentions. Leave ambiguous prompts for the writer."""
    examples = list(observations(facts))
    motivation = (interest(posting['description'], examples)
                  if any(MOTIVATION.fullmatch(q) for q in questions.values()) else None)
    vocabulary = terms(' '.join(f['quote'] for f in facts))
    resolved = {}
    for field, question in questions.items():
        choice = None
        if MOTIVATION.fullmatch(question):
            choice = motivation
        elif match := EXPERIENCE.fullmatch(question):
            topic = match['topic'].lower()
            role = re.fullmatch(r'as (?:a|an) ([a-z -]+)', topic)
            if role:
                name = role[1]
                initials = ''.join(word[0] for word in name.split()).upper()
                action = re.fullmatch(r'([a-z]{5,})(?:er|or)', name)
                for _, text, fact in examples:
                    explicit = re.match(rf'as an? {re.escape(name)}, I ', text, re.I)
                    abbreviated = (name == posting.get('title', '').lower() and len(initials) >= 2
                                   and re.match(rf'As an? {initials}, I ', text))
                    if explicit or abbreviated or action and text.startswith(f'I {action[1]}ed '):
                        choice = text, fact
                        break
            skill = re.fullmatch(r'(?:with|using|in) ([a-z+# -]+)', topic)
            if skill and terms(skill[1]) and len(skill[1].split()) <= 3:
                for tokens, text, fact in examples:
                    if skill[1] in text.lower() and terms(skill[1]) <= tokens:
                        choice = text, fact
                        break
            concrete = role or re.fullmatch(r'(?:at|[a-z]+ing) [a-z -]{3,45}', topic)
            if (not choice and concrete and terms(topic) and not terms(topic) & vocabulary
                    and not re.search(r'\b(?:and|or|how|why|when|would|if|our|this|your)\b', topic)):
                resolved[field] = Answer(source='draft unavailable', reason='No matching experience in your profile.')
        if choice:
            value, fact = choice
            evidence = {k: fact[k] for k in ('id', 'key', 'quote', 'source_kind', 'source_ref') if k in fact}
            resolved[field] = Answer(value=value, evidence=[evidence], source='profile draft',
                                     reason='Review this example from your profile before using it.')
    return resolved
