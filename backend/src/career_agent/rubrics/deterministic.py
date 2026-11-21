"""Measurements on the actual exported text, including unmarked packet bullets."""
import re
import unicodedata
from collections import Counter
from io import BytesIO

from pypdf import PdfReader

from ..profile_import import BULLET_MARKER, HEADINGS, PERIOD, PLACE, TITLE, _company_title
from ..profile_import_coverage import candidate_lines
from ..tailoring_render import _pdf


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
        if not dates or line.endswith('.'):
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


def bullets(text):
    lines = text.splitlines()
    rows = candidate_lines('\n'.join(line.strip() for line in lines))
    marked = {r.line: '\n'.join(lines[r.line - 1:r.line - 1 + len(r.text.splitlines())])
              for r in rows if r.kind == 'bullet'}
    continuation = {i for start, value in marked.items() for i in range(start + 1, start + len(value.splitlines()))}
    headers = {line for r in rows for line in r.role_header.splitlines()}
    section = None
    result = []
    in_dated_role = False
    for i, raw in enumerate(lines, 1):
        line = raw.strip()
        if i in marked:
            result.append(marked[i])
        elif heading(line):
            section = heading(line)
            in_dated_role = False
        elif PERIOD.search(line) and line in headers:
            in_dated_role = True
        elif (i not in continuation and section in ('experience', 'other') and line and line not in headers
              and not PERIOD.search(line) and not PLACE.fullmatch(line) and line.casefold() != 'remote'
              and (in_dated_role or len(line.split()) >= 4 or line.endswith('.'))):
            result.append(raw)
    return result


def row(points, verdict, evidence):
    return dict(points=int(points), verdict=verdict, evidence=evidence or 'none', fact_ids=[], flags=[])


def measurements(kind, text, original):
    lines = [line for line in text.splitlines() if line.strip()]
    sample = lines[0] if lines else 'none'
    if kind == 'cover':
        count = len(text.split())
        return {'length': row(250 <= count <= 400, f'{count} words', sample)}
    observed = bullets(text)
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
