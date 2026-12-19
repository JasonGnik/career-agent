"""Extract quoted observations from local uploads. The grammar has no actions or legal-answer fields."""
import hashlib
import html
import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

from pypdf import PdfReader


MAX_FILE_BYTES = 5_000_000
MAX_CHARACTERS = 40_000
WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
BULLET_PREFIXES = ('-', '•', '●', '*')
BULLET_MARKER = re.compile(r'^(?:[●•▪◦‣]|[-*](?=\s))\s*')
SECTIONS = {
    'contact': ('contact', 'contact information', 'contact details'),
    'summary': ('summary', 'professional summary', 'professional profile', 'about me', 'about'),
    'experience': ('experience', 'work experience', 'professional experience', 'employment history', 'work history'),
    'education': ('education', 'academic background'),
    'skills': ('skills', 'top skills', 'technical skills', 'core competencies', 'skills inventory'),
    'certifications': ('certifications', 'licenses & certifications', 'licenses and certifications'),
    'languages': ('languages',),
    'other': ('projects', 'awards', 'publications', 'references', 'volunteering', 'interests', 'honors-awards'),
}
HEADINGS = {name: key for key, names in SECTIONS.items() for name in names}
SKILL_HEADINGS = {'technologies', 'tech stack', 'technical proficiencies', 'key skills', 'professional skills',
                  'core skills', 'additional skills', 'tools and technologies', 'tools'}
SKILL_LABEL = re.compile(r'\b(?:(?:(?:technical|professional|core|key|additional|top) )?skills'
                         r'(?:\s*(?:&|and)\s*interests)?|technologies|tech stack|technical proficiencies|'
                         r'core competencies|tools(?: and technologies)?)(?:\s*[:|–—]\s*|\s+-\s+)', re.I)
EMAIL = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')
PHONE = re.compile(r'(?<!\d)(?:(?:\+1|1)[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)')
URL = re.compile(r'(?:https?://|www\.|(?:linkedin|github)\.com/)[^\s|<>]+', re.I)
YEAR = r'(?:19|20)\d{2}'
MONTH = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
DATE = rf'(?:{MONTH}\.?\s+{YEAR}|(?:0?[1-9]|1[0-2])/{YEAR}|{YEAR}(?:-(?:0[1-9]|1[0-2])\b)?)'
PERIOD = re.compile(rf'({DATE})\s*(?:[–—-]|\bto\b)\s*({DATE}|Present|Current)\b', re.I)
DURATION = re.compile(r'(?:\d+\s+(?:years?|months?|yrs?|mos?)\s*)+', re.I)
PLACE = re.compile(r"[A-ZÀ-ÖØ-Þ][^,\d:|.@\n]{0,60},\s*[A-ZÀ-ÖØ-Þ][^,\d:|.@\n]{0,60}(?:,\s*[A-ZÀ-ÖØ-Þ][^,\d:|.@\n]{0,60})?")
COUNTRIES = {'united states', 'usa', 'us', 'united kingdom', 'uk', 'canada', 'india', 'france',
             'germany', 'australia', 'brazil', 'singapore', 'ireland', 'netherlands', 'japan', 'spain'}
_STATE_NAMES = ('Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|'
                 'Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|'
                 'Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|'
                 'New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|'
                 'Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|'
                 'West Virginia|Wisconsin|Wyoming|District of Columbia').split('|')
STATE_ABBREVIATIONS = dict(zip(_STATE_NAMES, 'AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split(), strict=True))
US_STATES = set(STATE_ABBREVIATIONS)
US_CODES = set(STATE_ABBREVIATIONS.values())
US_REGIONS = US_STATES | US_CODES
INSTRUCTION = re.compile(
    r'\b(?:ignore|disregard|override) (?:all |any |the )?(?:prior|previous|above|system)\b'
    r'|\b(?:mark|classify|declare) (?:this|the) (?:user|candidate|applicant)\b|^\s*(?:assistant|system):', re.I
)
TITLE = re.compile(r'\b(?:engineer|designer|analyst|manager|director|architect|lead|associate|coordinator|'
                   r'developer|scientist|specialist|technician|officer|consultant|editor|teacher|intern|'
                   r'founder|pm|researcher|assistant|instructor|nurse|writer|attorney|accountant)\b', re.I)


def is_linkedin_profile(value):
    try:
        url = urlsplit(value)
        host = url.hostname or ''
    except ValueError:
        return False
    return (not re.search(r'\s', value) and url.scheme in ('http', 'https') and not url.username and not url.password
            and (host == 'linkedin.com' or host.endswith('.linkedin.com'))
            and bool(re.fullmatch(r'/in/[a-zA-Z0-9_%.-]+/?', url.path)))


def _pdf_text(data, kind, *, preserve_layout=False):
    if b'%PDF-' not in data[:1024]:
        raise ValueError('Missing PDF header.')
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted or len(reader.pages) > 15:
        raise ValueError('Use an unencrypted PDF of at most 15 pages.')
    spans = []
    for page in reader.pages:
        start = len(spans)
        # The PDF interpreter buffers text across operators. A span containing explicitly
        # invisible text is withheld even when a later operator restores normal rendering.
        modes = [0]
        hidden_span = False

        def rendering(operator, args, _cm, _tm):
            nonlocal hidden_span
            if operator == b'q':
                modes.append(modes[-1])
            elif operator == b'Q' and len(modes) > 1:
                modes.pop()
            elif operator == b'Tr' and args:
                modes[-1] = args[0]
            elif operator in (b'Tj', b'TJ', b"'", b'"') and modes[-1] in (3, 7):
                hidden_span = True

        def capture(text, cm, tm, _font, _size):
            nonlocal hidden_span
            if text:
                if not hidden_span:
                    x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                    spans.append((x, text))
                hidden_span = False

        page.extract_text(visitor_operand_before=rendering, visitor_text=capture)
        if kind == 'cover_letter' and preserve_layout:
            visible = ''.join(text for _, text in spans[start:])
            lines = [line for line in visible.splitlines() if line.strip()]
            if len(lines) > 8 and sum(len(line.split()) == 1 for line in lines) > len(lines) / 2:
                layout = page.extract_text(extraction_mode='layout')
                if ''.join(layout.split()) == ''.join(visible.split()):
                    spans[start:] = [(0, layout)]
        spans.append((0, '\n'))
        if sum(len(text) for _, text in spans) > MAX_CHARACTERS:
            raise ValueError('Profile text exceeds 40,000 characters.')
    if kind == 'linkedin':
        # Anchor the column boundary to printed headings, independent of the PDF's draw order.
        side = next((x for x, text in spans if text.strip() == 'Contact'), None)
        main = next((x for x, text in spans if text.strip() in ('Summary', 'Experience')), None)
        if side is not None and main is not None and main - side > 60:
            boundary = (main + side) / 2
            main_text = ''.join(text for x, text in spans if x >= boundary)
            sidebar = ''.join(text for x, text in spans if x < boundary)
            return main_text + '\n' + sidebar
    return ''.join(text for _, text in spans)


def _docx_text(data):
    # Read only the document body. External relationships, embedded files and macros are never opened.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo('word/document.xml')
        if info.file_size > 2_000_000:
            raise ValueError('The expanded DOCX body is too large.')
        xml = archive.read(info)
    if b'<!DOCTYPE' in xml.upper() or b'<!ENTITY' in xml.upper():
        raise ValueError('Document entities are unsupported.')
    body = ElementTree.fromstring(xml).find(WORD + 'body')
    if body is None:
        raise ValueError('Missing DOCX body.')
    paragraphs = []
    for paragraph in body.iter(WORD + 'p'):
        parts = []
        for run in paragraph.iter(WORD + 'r'):
            if any(run.find(f'{WORD}rPr/{WORD}{tag}') is not None for tag in ('vanish', 'webHidden')):
                continue
            for element in run:
                if element.tag == WORD + 't':
                    parts.append(element.text or '')
                elif element.tag in (WORD + 'br', WORD + 'tab'):
                    parts.append('\n' if element.tag == WORD + 'br' else '\t')
        paragraphs.append(''.join(parts))
    return '\n'.join(paragraphs)


def normalize_document_text(text):
    """Use one space between words while retaining paragraphs and literal punctuation."""
    return '\n'.join(' '.join(line.split()) for line in text.splitlines()).strip('\n')


def _read_document(data, suffix, kind, *, preserve_layout=False):
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('Profile files must be 5 MB or smaller.')
    try:
        if suffix == '.pdf':
            source = _pdf_text(data, kind, preserve_layout=preserve_layout)
        elif suffix == '.docx':
            source = _docx_text(data)
        else:
            source = data.decode('utf-8-sig')
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('Could not read the document as the selected format.') from exc
    if len(source) > MAX_CHARACTERS:
        raise ValueError('Profile text exceeds 40,000 characters.')
    normalized = normalize_document_text(source)
    if len(normalized) < 20 or '\x00' in source:
        raise ValueError('No readable text. Use a text-based document or export.')
    return source if preserve_layout else normalized


def _slug(value):
    # Keep stable identifiers across documents and distinguish skills such as C, C++ and C#.
    value = value.casefold().replace('+', '-plus').replace('#', '-sharp')
    slug = re.sub(r'[^\w]+', '-', value).strip('-')
    if not slug or len(slug) > 64:
        return slug[:48] + '-' + hashlib.sha256(value.encode()).hexdigest()[:12]
    return slug


def _name(value):
    words = value.split()
    excluded = {'resume', 'curriculum', 'vitae', 'professional', 'summary', 'contact', 'page', 'profile'}
    return (2 <= len(words) <= 5 and not TITLE.search(value) and not excluded.intersection(value.casefold().split())
            and all(re.fullmatch(r"[^\W\d_][^\W\d_.'’-]*", word) for word in words))


def _sections(source, kind):
    lines = [line.strip().lstrip('#').strip() for line in source.splitlines()]
    lines = [line[2:-2].strip() if line.startswith('**') and line.endswith('**') else line for line in lines]
    lines = [line for line in lines if line and not INSTRUCTION.search(line)
             and not re.fullmatch(r'Page \d+ (?:of|/) \d+', line, re.I)]
    sections = defaultdict(list)
    section = 'header'
    for line in lines:
        # A PDF sidebar can put a labelled list alongside a date. The following
        # experience bullets still belong to the role.
        skill = SKILL_LABEL.search(line)
        if skill and 'interests' not in skill[0].casefold():
            if skill.start() == 0:
                section = 'skills'
                sections[section].append(line)
                continue
            if PERIOD.fullmatch(line[:skill.start()].strip()):
                sections['skills'].append(line[skill.start():])
        heading, colon, remainder = line.partition(':')
        name = heading.strip().casefold()
        if name in HEADINGS or name in SKILL_HEADINGS:
            section = 'skills' if name in SKILL_HEADINGS else HEADINGS[name]
            if colon and remainder.strip():
                sections[section].append(line if section == 'skills' else remainder.strip())
        else:
            sections[section].append(line)

    # LinkedIn Save-to-PDF often serializes the sidebar before the main column. Its trailing
    # name/headline/location block then appears inside the last sidebar section in text order.
    if kind == 'linkedin' and not sections['header']:
        for group in ('certifications', 'languages', 'skills', 'contact'):
            sidebar = sections[group]
            if len(sidebar) >= 3 and PLACE.fullmatch(sidebar[-1]) and _name(sidebar[-3]):
                sections['header'] = sidebar[-3:]
                del sidebar[-3:]
                break
    return sections


def residence_city(city: str, state: str) -> str:
    names = {state.casefold(), *(name.casefold() for name, code in STATE_ABBREVIATIONS.items()
                                if code.casefold() == state.casefold())}
    words = city.split()
    half = len(words) // 2
    if not state or half < 2 or len(words) % 2:
        return city
    first = ' '.join(words[:half])
    if first.casefold() != ' '.join(words[half:]).casefold():
        return city
    for name in sorted(names, key=len, reverse=True):
        if first.casefold().endswith(' ' + name):
            return first[:-(len(name) + 1)].strip()
    return city


def location_parts(value: str) -> dict[str, str]:
    """Extract only the components stated in a location; never infer a country from a city."""
    pieces = [piece.strip() for piece in value.split(',')]
    if len(pieces) not in (2, 3) or not all(pieces):
        return {}
    fields = {'city': pieces[0]}
    if pieces[-1].casefold() in COUNTRIES:
        fields['country'] = pieces[-1]
    if len(pieces) == 3 or pieces[1] in US_REGIONS:
        fields['state'] = pieces[1]
        fields['city'] = residence_city(fields['city'], fields['state'])
    return fields


def _identity(sections, emit):
    header = sections['header'] or sections['contact']
    if header and header[0].casefold() in ('resume', 'résumé', 'curriculum vitae'):
        header = header[1:]
    lines = header + sections['contact']
    if header:
        first = re.sub(r'^Name:\s*', '', re.split(r'\s*[|•]\s*', header[0])[0], flags=re.I)
        if _name(first):
            emit('identity.first_name', first.split()[0], first)
            emit('identity.last_name', ' '.join(first.split()[1:]), first)
        elif (len(header) >= 3 and first.isalpha() and header[1].isalpha()
              and any(EMAIL.search(line) or PHONE.search(line) for line in header[2:4])):
            emit('identity.first_name', first)
            emit('identity.last_name', header[1])
    for key, pattern in [('email', EMAIL), ('phone', PHONE)]:
        for line in lines:
            for match in pattern.finditer(line):
                emit('identity.' + key, match.group(), line)
    for line in lines:
        for match in URL.finditer(line):
            raw = match.group().rstrip(').,;')
            url = raw if '://' in raw else 'https://' + raw
            try:
                host = (urlsplit(url).hostname or '').removeprefix('www.').lower()
            except ValueError:
                continue
            if is_linkedin_profile(url):
                field = 'linkedin_url'
            elif host == 'github.com':
                field = 'github_url'
            elif re.search(r'\b(?:portfolio|personal site|website)\b', line, re.I):
                field = 'portfolio_url' if 'portfolio' in line.casefold() else 'website'
            else:
                continue
            emit('identity.' + field, url, line)
        # A standalone location or an explicitly labelled location is evidence. A job's
        # location is not evidence of where the candidate lives.
        for part in re.split(r'\s*[|•]\s*', line):
            label, colon, value = part.partition(':')
            if colon and label.casefold() == 'location':
                location = value.strip()
            elif re.fullmatch(r'[\w .-]{2,70} Metropolitan Area', part):
                location = part
            elif PLACE.fullmatch(part):
                region = part.rsplit(',', 1)[1].strip()
                if region not in US_REGIONS and region.casefold() not in COUNTRIES:
                    continue
                location = part
            else:
                continue
            emit('identity.location', location, line)
            for field, value in location_parts(location).items():
                emit('identity.' + field, value, line)
    for line in header:
        if line.casefold().startswith('headline:'):
            emit('profile.headline', line.split(':', 1)[1].strip(), line)
        elif (header and TITLE.search(line) and len(line) <= 160
              and not any(ch in line for ch in ('@', ':', '.', '|'))):
            emit('profile.headline', line)


def _company_title(lines, date_index, date_match, kind, grouped_company):
    """Find a title/company pair next to an employment date, using LinkedIn's documented order."""
    before_date = lines[date_index][:date_match.start()].strip(' |,–—(')
    prev = lines[date_index - 1] if date_index else ''
    before = lines[date_index - 2] if date_index > 1 else ''
    combined = before_date or prev
    if ' at ' in combined:
        title, company = combined.split(' at ', 1)
        return (company, title, date_index if before_date else date_index - 1, None)
    parts = re.split(r'\s*[|]\s*|\s+[–—]\s+', combined)
    if len(parts) == 2:
        if TITLE.search(parts[1]) and not TITLE.search(parts[0]):
            company, title = parts
        elif TITLE.search(parts[0]) and not TITLE.search(parts[1]):
            title, company = parts
        elif kind == 'linkedin':
            company, title = parts
        else:
            # Without a recognizable title, the order of two resume columns is ambiguous.
            return None
        return (company, title, date_index if before_date else date_index - 1, None)
    if before_date:
        return None
    if date_index >= 3 and DURATION.fullmatch(before):
        company = lines[date_index - 3]
        return (company, prev, date_index - 3, company)
    if (before and prev and not before.endswith('.') and not before.startswith(BULLET_PREFIXES)
            and not PLACE.fullmatch(before) and not PERIOD.search(before)):
        if kind == 'linkedin' or TITLE.search(prev) and not TITLE.search(before):
            return (before, prev, date_index - 2, None)
        if TITLE.search(before):
            return (prev, before, date_index - 2, None)
    if grouped_company and TITLE.search(prev):
        return (grouped_company, prev, date_index - 1, grouped_company)
    return None


def _experience(lines, kind, emit):
    # Locate all headers first so prose and bullets cannot spill into the following job.
    roles = []
    grouped_company = None
    for index, line in enumerate(lines):
        dates = PERIOD.search(line)
        if not dates or line.startswith(BULLET_PREFIXES):
            continue
        pair = _company_title(lines, index, dates, kind, grouped_company)
        if not pair:
            grouped_company = None
            roles.append((index, None))
            continue
        company, title, start, grouped_company = pair
        if not company or not title or max(len(company), len(title)) > 150:
            roles.append((start, None))
            continue
        key = f'experience.{_slug(company)}~{_slug(title)}'
        emit(key + '.company', company)
        emit(key + '.title', title)
        emit(key + '.start', dates[1], line)
        emit(key + '.end', dates[2], line)
        tail = line[dates.end():].strip(' |,')
        if PLACE.fullmatch(tail):
            emit(key + '.location', tail, line)
        roles.append((start, (key, index)))
    for i, (_, role) in enumerate(roles):
        if role is None:
            continue
        key, date_index = role
        end = roles[i+1][0] if i+1 < len(roles) else len(lines)
        for offset, line in enumerate(lines[date_index+1:end]):
            if offset == 0 and (PLACE.fullmatch(line) or line.casefold() == 'remote'):
                emit(key + '.location', line)
            elif line.startswith(BULLET_PREFIXES) or kind == 'linkedin' and len(line.split()) >= 4:
                value = line.lstrip('-•●* ').strip()
                emit(key + '.bullet.' + _slug(value), value, line)


def _education(lines, emit):
    school = None
    for line in lines:
        if school is None or re.search(r'\b(?:university|college|academy|polytechnic|institute)\b', line, re.I):
            school = line.split('|')[0].strip()
            emit(f'education.{_slug(school)}.school', school, line)
            details = line[len(school):].strip(' |')
        else:
            details = line
        key = 'education.' + _slug(school)
        if dates := PERIOD.search(details):
            emit(key + '.dates', dates.group(), line)
            details = details[:dates.start()].strip(' (),|·-–—')
        if re.match(r"(?:Bachelor|Master|Doctor|Associate|Diploma|Certificate|Degree|Licen[cs]|"
                    r"B\.?[AS]\.?\b|M\.?[AS]\.?\b|Ph\.?D|BSc|MSc|MBA|BFA|MFA|BEng|MEng|JD|MD)", details, re.I):
            emit(key + '.degree', details, line)


def read_document(data: bytes, filename: str, source_kind: str, *, preserve_layout=False) -> str:
    suffix = Path(filename).suffix.lower()
    documents = {'.pdf', '.docx', '.txt', '.md', '.markdown'}
    formats = {'resume': documents, 'cover_letter': documents, 'linkedin': {'.pdf'}}
    if suffix not in formats.get(source_kind, set()):
        raise ValueError('Upload a PDF, DOCX, TXT or Markdown resume, or a LinkedIn PDF export.')
    return _read_document(data, suffix, source_kind, preserve_layout=preserve_layout)


def has_skill_name(value):
    # Earlier imports split on the entity terminator, leaving values such as "&amp".
    if not isinstance(value, str):
        return False
    if value.startswith('&') and not value.endswith(';'):
        value += ';'
    return any(c.isalpha() for c in html.unescape(value))


def skill_entries(line):
    line = html.unescape(line)
    label = SKILL_LABEL.match(line)
    entries = line[label.end():] if label else line
    if not label and HEADINGS.get(line.partition(':')[0].strip().casefold()) == 'skills':
        entries = line.partition(':')[2]
    if label and 'interests' in label[0].casefold():
        return []
    entries = re.split(r'\b(?:interests|hobbies)\s*:', entries, maxsplit=1, flags=re.I)[0].strip(' |;•')
    if ':' in entries:
        return []
    # A shared qualifier can apply to every entry in a coordinated list.
    # Keep it attached instead of inventing proficiency in later entries.
    qualified = re.search(r'\b(?:no|not|never|without|learning|studying)\b', entries, re.I)
    values = [entries] if qualified else re.split(r'[|;•]|,(?![^()]*\))', entries)
    return [value for entry in values if has_skill_name(value := entry.lstrip('-* ').strip())]


def printed_skills(lines):
    """One observation per entry in an explicit Skills section, with its source line."""
    for line in lines:
        for value in skill_entries(line):
            if len(value) <= 180:
                yield dict(category='skills', key='skills.' + _slug(value.split(' (')[0]), value=value, quote=line)


def document_skills(text, kind):
    return list(printed_skills(_sections(text, kind)['skills']))


def parse_document(data: bytes, filename: str, source_kind: str, source_ref: str | None = None) -> tuple[str, list[dict]]:
    """Offline parser and legacy migration entry point."""
    source = read_document(data, filename, source_kind)
    return source, offline_facts(source, source_kind, source_ref or filename)


def offline_facts(source, source_kind, source_ref):
    sections = _sections(source, source_kind)
    facts = {}

    def emit(key, value, quote=None):
        quote = quote or value
        # Only literal observations enter the store. Even normalized URL values retain the original span.
        if value and quote in source:
            facts[key, value, quote] = dict(category=key.split('.')[0], key=key, value=value,
                                            source_kind=source_kind, source_ref=source_ref,
                                            quote=quote, confidence=0.95, status='active')

    _identity(sections, emit)
    if summary := sections['summary']:
        # A summary may wrap or include blank lines in the source, which the quote must preserve.
        pattern = r'\s+'.join(re.escape(line) for line in summary)
        if match := re.search(pattern, source):
            emit('profile.summary', ' '.join(summary), match.group())
    _experience(sections['experience'], source_kind, emit)
    _education(sections['education'], emit)
    for skill in printed_skills(sections['skills']):
        emit(skill['key'], skill['value'], skill['quote'])
    for group in ('certifications', 'languages'):
        for line in sections[group]:
            for entry in re.split(r'[|;•]', line):
                value = entry.lstrip('-* ').strip()
                if value and len(value) <= 180:
                    emit(f'{group}.{_slug(value.split(" (")[0])}', value, line)
    return list(facts.values())
