"""Measurements on the actual exported text, including unmarked packet bullets."""
import re
import unicodedata
from collections import Counter, defaultdict
from io import BytesIO

from pypdf import PdfReader

from ..profile_import import BULLET_MARKER, HEADINGS, PERIOD, PLACE, TITLE, _company_title
from ..profile_import_coverage import candidate_lines
from ..tailoring_render import _pdf

SHORT_LETTER_WORDS = 150


def heading(line):
    return HEADINGS.get(line.strip().rstrip(':').casefold())


def roles(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    history, unknown, grouped = [], [], None
    section = None
    header_starts = set()
    dated_lines = set()
    for index, line in enumerate(lines):
        section = heading(line) or section
        if section not in (None, 'experience', 'other') or BULLET_MARKER.match(line):
            continue
        if TITLE.search(line) and (' at ' in line or ' | ' in line) and not line.endswith('.'):
            header_starts.add(index)
        dates = PERIOD.search(line)
        # A terminal period after the end date is ordinary header punctuation.
        # Keep ignoring prose sentences with a date buried in their body.
        if not dates:
            continue
        if line.endswith('.'):
            prefix = line[:dates.start()].strip()
            if (line[dates.end():].strip() != '.' or
                    (prefix and not (TITLE.search(prefix) and (' at ' in prefix or '|' in prefix)))):
                continue
        pair = _company_title(lines, index, dates, 'resume', grouped)
        if pair:
            company, title, start, grouped = pair
            dated_lines.update(range(start, index + 1))
            history.append((title.strip(), company.strip(), dates[1], dates[2]))
        else:
            unknown.append(line)
    unknown.extend(lines[i] for i in sorted(header_starts - dated_lines))
    return history, unknown


def role_bullets(text):
    lines = text.splitlines()
    rows = candidate_lines('\n'.join(line.strip() for line in lines))
    marked = {r.line: '\n'.join(lines[r.line - 1:r.line - 1 + len(r.text.splitlines())])
              for r in rows if r.kind == 'bullet'}
    continuation = {i for start, value in marked.items() for i in range(start + 1, start + len(value.splitlines()))}
    headers = {line for r in rows for line in r.role_header.splitlines()}
    section = None
    result = []
    in_dated_role = False
    current_header = ''
    dated = {r.line: r.role_header for r in rows if r.kind == 'date'}
    marked_headers = {r.line: r.role_header for r in rows if r.kind == 'bullet'}
    for i, raw in enumerate(lines, 1):
        line = raw.strip()
        if i in marked:
            result.append((marked_headers[i], marked[i]))
        elif heading(line):
            section = heading(line)
            in_dated_role = False
            current_header = ''
        elif i in dated:
            in_dated_role = True
            current_header = dated[i]
        elif (i not in continuation and section in ('experience', 'other') and line and line not in headers
              and not PERIOD.search(line) and not PLACE.fullmatch(line) and line.casefold() != 'remote'
              and (in_dated_role or len(line.split()) >= 4 or line.endswith('.'))):
            result.append((current_header, raw))
    return result


def row(points, verdict, evidence):
    return dict(points=int(points), verdict=verdict, evidence=evidence or 'none', fact_ids=[], flags=[])


def literal(phrase):
    return re.compile(r'(?<![\w+#])' + r'\s+'.join(re.escape(w) for w in phrase.split()) + r'(?![\w+#])', re.I)


def must_phrases(items):
    terms = [i['title'] for i in items if i['id'].startswith('term.')]
    common = set('a an and are as at be by candidate experience for have in is knowledge must of or required '
                 'skills the to with years you your'.split())
    phrases = []
    for item in items:
        if not item['id'].startswith('must.'):
            continue
        quote = item['posting_quote']
        words = re.findall(r'[\w+#-]+', quote.casefold())
        names = {a + ' ' + b for a, b in zip(words, words[1:]) if a not in common and b not in common}
        # A one-word qualification (e.g. SQL) can also be the entire must-have.
        candidates = terms + ([item['title']] if len(item['title'].split()) == 1 else [])
        names.update(t for t in candidates if t.strip() and literal(t).search(quote))
        phrases.extend((item['id'], literal(name)) for name in sorted(names))
    return phrases


def lead_position(grouped, items, facts):
    phrases = must_phrases(items)
    sources = defaultdict(dict)
    for fact in facts:
        parts = fact['key'].split('.', 2)
        if len(parts) == 3 and parts[0] == 'experience':
            sources[parts[1]][parts[2]] = fact
    bullets_by_header = defaultdict(list)
    for header, bullet in grouped:
        if header:
            bullets_by_header[header].append(bullet)
    matches = []
    for header, bullets in bullets_by_header.items():
        source_roles = [fields for fields in sources.values() if fields.get('company', {}).get('value')
                        and literal(fields['company']['value']).search(header)]
        if len(source_roles) > 1:
            source_roles = [fields for fields in source_roles if fields.get('title', {}).get('value')
                            and literal(fields['title']['value']).search(header)]
        if len(source_roles) != 1:
            continue
        supported = [(key, pattern, fact['id']) for key, pattern in phrases
                     for field, fact in source_roles[0].items() if field.startswith('bullet.')
                     and pattern.search(fact['quote'])]
        match = next((dict(position=i, criterion=key, evidence=bullet, fact_id=fid, role=header)
                      for i, bullet in enumerate(bullets, 1)
                      for key, pattern, fid in supported if pattern.search(bullet)), None)
        if match:
            matches.append(match)
    if not matches:
        return row(0, 'No role with a verifiable must-have phrase in a bullet.', '')
    leading = sum(m['position'] == 1 for m in matches)
    details = ', '.join(f"{m['criterion']} at bullet {m['position']}" for m in matches)
    example = next((m for m in matches if m['position'] != 1), matches[0])
    result = row(int(leading > 0) + int(leading == len(matches)),
                 f'{leading}/{len(matches)} matching roles lead with must-have evidence. {details}', example['evidence'])
    return {**result, 'fact_ids': list(dict.fromkeys(m['fact_id'] for m in matches)), 'role_matches': matches}


def measurements(kind, text, original, items=(), facts=()):
    lines = [line for line in text.splitlines() if line.strip()]
    sample = lines[0] if lines else 'none'
    if kind == 'cover':
        count = len(text.split())
        level = int(SHORT_LETTER_WORDS <= count <= 450) + int(250 <= count <= 400)
        return {'length': {**row(level, f'{count} words', sample), 'words': count}}
    grouped = role_bullets(text)
    observed = [bullet for _, bullet in grouped]
    keys = [' '.join(re.findall(r'\w+|[+#]', BULLET_MARKER.sub('', b.strip()).casefold())) for b in observed]
    counts = Counter(keys)
    duplicate = next((b for b, key in zip(observed, keys) if counts[key] > 1), None)
    def word_count(bullet):
        return len(BULLET_MARKER.sub('', bullet.strip()).split())
    longest = max(observed, key=word_count, default='')
    words = word_count(longest)
    try:
        pages = len(PdfReader(BytesIO(_pdf([(line, bool(heading(line))) for line in lines], 'Rubric'))).pages)
    except ValueError:  # The standard export font rejected a glyph.
        pages = None
    hazard = next((line for line in lines if
                   re.search(r'\t|\S {3,}\S|^\s*\||<\/?(?:table|tr|td|div|p)\b', line, re.I)
                   or (line.count('|') >= 2 and not PERIOD.search(line) and '@' not in line)
                   or any(unicodedata.category(c) in {'So', 'Cs', 'Cc', 'Cf', 'Co'} or 'BOX DRAWINGS' in unicodedata.name(c, '')
                          for c in line)), None)
    headings = [line for line in lines if heading(line) in ('experience', 'skills', 'education', 'summary')]
    before, missed_base = roles(original)
    after, missed_doc = roles(text)
    intact = bool(before and before == after and not (missed_base or missed_doc))
    proof = next((line for line in lines if PERIOD.search(line)), None)
    return {
        'lead': lead_position(grouped, items, facts),
        'duplicates': row(bool(observed) and not duplicate,
                          f'{len(observed)} bullets, {sum(n-1 for n in counts.values())} repeated',
                          duplicate or longest),
        'brevity': row(int(words <= 35) + int(pages is not None and 1 <= pages <= 2) if observed else 0,
                       f'Longest bullet {words} words, standard rendering {pages or "unavailable"} pages', longest),
        'parser': row(bool(headings) and not hazard, 'Layout/glyph signal' if hazard else
                      'Recognized heading' if headings else 'No recognized qualification heading',
                      hazard or next(iter(headings), None)),
        'history': row(intact, f'{len(before)} original and {len(after)} graded role tuples, '
                       f'{len(missed_doc) + len(missed_base)} unresolved headers, '
                       + ('match' if intact else 'unverified or changed'), proof),
    }
