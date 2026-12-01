"""Mechanical checks on the deck's cover letter, without another generation pass."""
import re

from .claim_checker import sentence_texts


_WORD = re.compile(r"[A-Za-z]+(?:[-‐‑–][A-Za-z]+)*")
_FUNCTION = set("a an as at by during for from in into on one that the these this those through to when while "
                "with without after before across and but if my our their your i we it you they over more".split())
_INDUSTRY = re.compile(r'(?:pharma(?:ceutical)?s?|biotech(?:nology)?|healthcare|clinical|medical|'
                       r'aerospace|aviation|automotive|defen[cs]e|military|banking|fintech|financial|'
                       r'insurance|retail|telecom(?:munications)?|hospitality|manufacturing|logistics|'
                       r'government|federal|education|energy|oil|gas|semiconductor|cybersecurity)', re.I)
_INTRO = re.compile(r'^((?:As|At|In|During|While|Working|With|On|For)\b[^,;.!?]{3,150}),\s*(.+)$', re.I)


def _unsupported(sentence, source):
    for match in _WORD.finditer(sentence):
        word = match[0]
        token = word.casefold()
        if token in _FUNCTION or (match.start() == 0 and sentence.casefold().startswith('thank you ')):
            continue
        # An ordinary introductory participle takes a capital only because it starts a sentence.
        proper = word[0].isupper() and (match.start() > 0 or not token.endswith(('ing','ed')) or word.isupper())
        compound = any(c in word for c in '-‐‑–')
        if (proper or compound or _INDUSTRY.fullmatch(word)) and not re.search(
                r'(?<!\w)' + re.escape(re.sub(r'[-‐‑–]', ' ', token)) + r'(?!\w)', source):
            return True
    return False


def grounded_letter_text(text, quotes, posting, purpose):
    source = re.sub(r'[-‐‑–]', ' ', ' '.join([*quotes, posting]).casefold())
    clean = []
    for sentence in sentence_texts(text):
        candidate = quotes or purpose == 'evidence' or re.search(r'\b(?:I|my|me|we|our)\b', sentence, re.I)
        if candidate and _unsupported(sentence, source):
            intro = _INTRO.match(sentence)
            if not intro or not re.match(r'(?:I|we|my|our)\b', intro[2], re.I) or _unsupported(intro[2], source):
                continue
            sentence = intro[2][:1].upper() + intro[2][1:]
        clean.append(sentence)
    return ' '.join(clean)


def _article(match):
    article, word = match.groups()
    lower = word.casefold()
    if word.isupper() and len(word) <= 5 and lower not in {'nasa','nato','unesco'}:
        vowel = word[0] in 'AEFHILMNORSX'
    else:
        vowel = bool(re.match(r'honest|honou?r|hour|heir|[aeiou]',lower)) and not re.match(
            r'uni(?:t|v|f|q|on)|us(?:e|er|ual)|eur|one\b|once\b', lower)
    corrected = 'an' if vowel else 'a'
    return (corrected.capitalize() if article[0].isupper() else corrected) + ' ' + word


def polish_paragraphs(paragraphs, purposes, framing):
    """Keep whole sentences, preferring quantified evidence when the body must shrink."""
    seen, openers = set(), set()
    result = [[] for _ in paragraphs]
    for i, paragraph in enumerate(paragraphs):
        for unit in paragraph:
            for sentence in sentence_texts(unit):
                sentence = re.sub(r'\b([Aa]n?)\s+([A-Za-z]+)\b', _article, sentence)
                original = ' '.join(re.findall(r'\w+',sentence.casefold()))
                if not original or original in seen:
                    continue
                intro = _INTRO.match(sentence)
                if intro and len(intro[1].split()) >= 3:
                    lead = intro[1].casefold()
                    if lead in openers and re.match(r'(?:I|we|my|our|the|it|this)\b',intro[2],re.I):
                        sentence = intro[2][:1].upper() + intro[2][1:]
                    openers.add(lead)
                final = ' '.join(re.findall(r'\w+',sentence.casefold()))
                if final not in seen:
                    result[i].append(sentence)
                seen.update((original,final))
    words = len(framing.split()) + sum(len(s.split()) for p in result for s in p)
    # Within each priority, remove the last sentence first. Keep the opening and closing as long as possible.
    candidates = [(purposes[i] != 'evidence', bool(re.search(r'\d',s)), -i, -j)
                  for i,p in enumerate(result) for j,s in enumerate(p)]
    for _, _, neg_i, neg_j in sorted(candidates):
        if words <= 280:
            break
        i, j = -neg_i, -neg_j
        words -= len(result[i][j].split())
        result[i][j] = ''
    return [[s for s in p if s] for p in result]
