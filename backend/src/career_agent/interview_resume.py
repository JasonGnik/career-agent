"""Stage the original résumé and its literal, editable observations for one review."""
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re

from . import application_intake, interview_model
from .applications import _write
from .profile_facts import MEDIA_TYPES, _insert, _merge_observation, save_original
from .profile_import import BULLET_MARKER, PERIOD, TITLE, _sections, _slug, offline_facts, read_document
from .profile_model_import import source_span
from .store import ident


JOB = ('previous_company', 'previous_title', 'previous_start', 'previous_end', 'previous_duties')


def experience_years(jobs):
    """Estimate in half years, counting concurrent jobs only once."""
    today = date.today()
    now = today.year * 12 + today.month

    def month(text):
        if text.lower() in ('present', 'current', 'ongoing', 'now'):
            return now
        for fmt in ('%B %Y', '%b %Y', '%m/%Y', '%Y-%m', '%Y'):
            try:
                parsed = datetime.strptime(text.replace('.', ''), fmt)
                return parsed.year * 12 + parsed.month
            except ValueError:
                continue

    months = set()
    for job in jobs:
        start = month(job.get('previous_start', ''))
        end = month(job.get('previous_end', ''))
        if not start or not end or start > end or end > now or now - start > 80 * 12:
            return None
        months.update(range(start, end + 1))
    if months:
        return len(months) // 6 / 2


def history(facts):
    jobs, schools = {}, {}
    for fact in facts:
        category, _, path = fact['key'].partition('.')
        row, _, part = path.partition('.')
        if category == 'experience':
            if part.startswith('bullet.'):
                part = 'duties'
            if 'previous_' + part in JOB:
                jobs.setdefault(row, {}).setdefault('previous_' + part, fact['value'])
        if category == 'education':
            key = {'degree': 'credential', 'discipline': 'major', 'dates': 'school_dates', 'school': 'school'}.get(part)
            if key:
                schools.setdefault(row, {})[key] = fact['value']
    return list(jobs.values()), list(schools.values())


def _job_columns(text):
    """Infer column order only when recognizable job titles agree across the work section."""
    lines = _sections(text, 'resume')['experience']
    headers = {}
    positions = set()
    for index, line in enumerate(lines):
        columns = re.split(r'\s*\|\s*|\t+| {3,}', line)
        if len(columns) != 3 or not PERIOD.fullmatch(columns[2]) or BULLET_MARKER.match(line):
            continue
        headers[index] = columns
        titles = [i for i in (0, 1) if TITLE.search(columns[i])]
        if len(titles) == 1:
            positions.add(titles[0])
    if len(positions) != 1:
        return text
    title = positions.pop()
    replacements = {}
    for index, columns in headers.items():
        replacements[lines[index]] = f'{columns[title]} at {columns[1 - title]} | {columns[2]}'
        if index + 1 < len(lines) and index + 1 not in headers:
            duty = lines[index + 1]
            if duty.endswith('.') and not BULLET_MARKER.match(duty) and not PERIOD.search(duty):
                replacements[duty] = '- ' + duty
    return '\n'.join(replacements.get(line.strip(), line) for line in text.splitlines())


def _draft(text):
    from .interview_intake import FIELDS, _prefill, _validate

    local = offline_facts(_job_columns(text), 'resume', 'draft')
    answers = _prefill(local, None)
    jobs, schools = history(local)
    totals = re.findall(r'(?<![\d.])(\d+(?:\.5)?)\+?\s*(?:years?|yrs?)\s+(?:of\s+)?'
                        r'(?:(?:total|relevant|professional|work|industry)\s+)*experience\b', text, re.I)
    years = float(totals[0]) if len(totals) == 1 else experience_years(jobs)
    if years is not None:
        answers['years.experience'] = years
    past = []
    for job in jobs:
        if job.get('previous_end', '').lower() in ('present', 'current', 'ongoing', 'now'):
            for part in ('start', 'duties'):
                if value := job.get('previous_' + part):
                    answers['current_' + part] = value
        elif job.get('previous_company'):
            past.append(job)
    schools = [row for row in schools if not application_intake.degree_level(row.get('school', ''))]
    for group in (past, schools):
        for number, row in enumerate(group, 1):
            answers.update({application_intake._row_key(k, number): v for k, v in row.items()})
    skills = [f['value'] for f in local if f['category'] == 'skills']
    if skills:
        answers['skills'] = list(dict.fromkeys(skills))[:100]
    valid = {}
    for key, value in answers.items():
        try:
            _validate(key, value, FIELDS.get(key) or application_intake.history_field(key))
            valid[key] = value
        except ValueError:
            continue
    return valid


def _enrich(store, scope, resume):
    """Use the résumé alone for suggestions. Only direct answers can set preferences."""
    from .interview_intake import FIELDS, _validate

    saved = store.get(scope, 'settings', 'interview') or {}
    session = {} if saved.get('confirmed') else saved.get('session', {})
    run_id = resume['run_id'] = session.get('run_id') or 'interview-' + ident()
    text = resume['document']['text']
    try:
        proposal = interview_model.extract(store, scope, run_id, text, [], {}, FIELDS)
    except ValueError:
        resume['warning'] = 'Model unavailable. We read your résumé locally. Check the details before confirming.'
        return
    allowed = {'legal_name', 'email', 'phone', 'city', 'state', 'street_address', 'postal_code', 'location',
               'current_company', 'linkedin_url', 'degree.held', 'years.experience', 'skills', 'domains',
               'experience_summary', 'summary', 'adjacent_roles'}
    for key, value in proposal['values'].items():
        field = FIELDS.get(key) or application_intake.history_field(key)
        if not field or (key not in allowed and field['group'] not in ('Work history', 'Education', 'Links')):
            continue
        try:
            _validate(key, value, field)
        except ValueError:
            continue
        if key == 'adjacent_roles':
            resume['suggestions'] = value
        elif key in ('experience_summary', 'summary', 'domains'):
            resume['values'][key] = value
        elif key not in resume['values']:
            if isinstance(value, str) and key != 'degree.held':
                literal = value.removeprefix('https://').rstrip('.')
                if not source_span(text.casefold(), literal.casefold()):
                    continue
            resume['values'][key] = value


def import_resume(store, scope, filename, content, *, enrich=False):
    from .interview_intake import interview

    name = Path(filename.replace('\\', '/')).name
    if len(name) > 255:
        raise ValueError('Use a shorter résumé filename.')
    text = read_document(content, name, 'resume', preserve_layout=True)
    answers = _draft(text)
    digest = hashlib.sha256(content).hexdigest()
    doc_id = hashlib.sha256(json.dumps([scope, 'resume', digest]).encode()).hexdigest()
    suffix = Path(name).suffix.lower()
    original = dict(storage_key=doc_id + suffix, sha256=digest, size=len(content), media_type=MEDIA_TYPES[suffix])
    save_original(store, original, content)
    document = dict(name=name, original_file=original, text=text, source_kind='resume', untrusted=True,
                    extractor_version='text-v1')
    resume = dict(id=doc_id, document=document, values=answers)
    if enrich and interview_model.availability(store.app_path.parent):
        _enrich(store, scope, resume)
    return interview(store, scope, resume=resume)


def reconcile(imported, existing):
    """Protect corrections, including when they invalidate related résumé details."""
    for key in ('city', 'state', 'country', 'location'):
        if key in imported and key in existing and existing[key] and imported[key].casefold() != existing[key].casefold():
            for part in ('location', 'city', 'state', 'country', 'postal_code', 'street_address'):
                imported.pop(part, None)
            break
    for key in existing:
        imported.pop(key, None)


def publish_resume(db, scope, resume, stamp):
    from .interview_intake import APP_KEYS, _answer

    doc_id, document = resume['id'], resume['document']
    name = document['name']
    _write(db, scope, 'settings', 'finder_resume', dict(document_id=doc_id, name=name, imported_at=stamp), stamp)
    if db.execute("SELECT 1 FROM records WHERE scope=? AND kind='document' AND id=?", (scope, doc_id)).fetchone():
        return
    _write(db, scope, 'document', doc_id, document, stamp)
    _insert(db, scope, dict(category='document', key='document.resume.' + doc_id, value=name, quote=name,
                            source_kind='resume', source_ref=doc_id, confidence=1), stamp)
    answers = resume['values']
    evidence = {}
    for key, value in answers.items():
        if key in APP_KEYS or key == 'legal_name' or application_intake.history_field(key):
            for fact in _answer(key, value):
                evidence[fact['key']] = fact['value']
    for skill in answers.get('skills', []):
        evidence['skills.' + _slug(skill)] = skill
    for path, value in evidence.items():
        if isinstance(value, str) and (quote := source_span(document['text'], value.removeprefix('https://'))):
            _merge_observation(db, scope, dict(category=path.split('.')[0], key=path, value=value, quote=quote,
                                               source_kind='resume', source_ref=doc_id, confidence=0.95), stamp)
