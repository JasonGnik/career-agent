"""Immutable user-authored material versions and idempotent draft requests.

No credential, provider or browser access. All helpers preserve candidate scope.
"""
import hashlib
import json
import re
from .letter_policy import get_policy
from .applications import get_application_profile
from .store import ident, now
from .writing_models import MaterialInput

HARNESS_VERSION = 'writing-v0.1'


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def writing_evidence(source):
    """Stable source-bound excerpts, with full source retained in the run snapshot."""
    excerpts = []
    if source.get('source_kind') == 'job_description':
        header = '\n'.join(source['text'].splitlines()[:3])[:1400].strip()
        if len(header) >= 40:
            excerpts.append({'evidence_id': 'we:' + _fingerprint([source['source_id'], header])[:20], 'quote': header})
    for match in re.finditer(r'[^\n]+', source['text']):
        text = match.group().strip()
        while text:
            end = min(len(text), 1400)
            if end < len(text):
                boundary = text.rfind('. ', 200, end)
                if boundary >= 200:
                    end = boundary + 1
                else:
                    boundary = text.rfind(' ', 200, end)
                    if boundary >= 200: end = boundary
            quote, text = text[:end].strip(), text[end:].strip()
            if len(quote) < 8: continue
            excerpts.append({'evidence_id': 'we:' + _fingerprint([source['source_id'], quote])[:20], 'quote': quote})
    return excerpts


def document_source(document):
    """Repair pathological PDF whitespace without rewriting any candidate words.

    Original text remains in the immutable upload record. User-authored materials are
    never normalized. Only clearly fragmented extraction gets a derived working view.
    """
    raw = document['text']
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    fragmented = len(lines) >= 40 and sum(len(line.split()) <= 2 for line in lines) / len(lines) >= .8
    text = raw
    if fragmented:
        text = ' '.join(raw.split())
        text = re.sub(r'\s*●\s*', '\n● ', text)
        text = re.sub(r'\s+(EXPERIENCE|SELECTED PROJECTS|EDUCATION|SKILLS & INTERESTS)\b', r'\n\n\1\n', text)
        # Recover obvious role headings after a preceding sentence; whitespace only.
        text = re.sub(r'(?<=[.!?]) (?=[^\n.!?]{1,100}\|)', '\n\n', text)
    return {'source_id': 'document:' + document['id'], 'text': text, 'name': document['name'],
            'version': 1, 'source_kind': 'uploaded_resume',
            'source_text_sha256': hashlib.sha256(raw.encode()).hexdigest(),
            'normalization': 'whitespace_layout_v1' if fragmented else 'none'}


def list_materials(store, scope):
    return store.all(scope, 'writing_material')


def material_versions(store, scope, material_id):
    return sorted([r for r in store.all(scope, 'writing_material_revision') if r.get('material_id') == material_id],
                  key=lambda r: r['version'], reverse=True)


def save_material(store, scope, kind, name, text, role_family='', material_id=None, expected_version=None, *, preferred=None):
    args = MaterialInput(kind=kind, name=name, text=text, role_family=role_family,
                         material_id=material_id, expected_version=expected_version)
    stamp, mid, rid = now(), args.material_id or ident(), ident()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT payload,created_at FROM records WHERE scope=? AND kind=? AND id=?',
                         (scope, 'writing_material', mid)).fetchone()
        prior = json.loads(row['payload']) if row else None
        if args.material_id and prior is None:
            raise ValueError('Material not found in this candidate scope')
        if prior and prior['kind'] != kind:
            raise ValueError('A material kind cannot change between revisions')
        if prior and args.expected_version != prior['version']:
            raise ValueError('Material changed; reload its latest version before saving')
        if not prior and args.expected_version is not None:
            raise ValueError('New materials have no previous version')
        fields = {'kind': kind, 'name': args.name.strip(), 'text': args.text, 'role_family': args.role_family.strip()}
        if kind == 'cover_letter_base':
            fields['preferred'] = (prior or {}).get('preferred', False) if preferred is None else preferred
        if prior and all(prior.get(k, False) == v for k, v in fields.items()):
            return {'id': mid, **prior, 'created_at': row['created_at']}
        payload = {**fields, 'revision_id': rid, 'version': prior['version'] + 1 if prior else 1,
                   'origin': 'user', 'updated_at': stamp}
        revision = {**payload, 'material_id': mid}
        db.execute('INSERT INTO records VALUES (?,?,?,?,?)',
                   (scope, 'writing_material_revision', rid, json.dumps(revision), stamp))
        db.execute('INSERT INTO records VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id) DO UPDATE SET payload=excluded.payload',
                   (scope, 'writing_material', mid, json.dumps(payload), stamp))
    return {'id': mid, **payload, 'created_at': row['created_at'] if row else stamp}


def material_sources_snapshot(store, scope):
    """Freeze at campaign creation; do not expose this private payload to discovery."""
    return {'documents': store.all(scope, 'document')[:1], 'materials': list_materials(store, scope)}


def writing_inputs_changed(store, scope, run):
    """Compare source versions, not observation timestamps or review annotations."""
    snapshot = run.get('snapshot', {})
    if run.get('engineering_test'):
        return False  # Explicit test snapshots are not saved user-material versions.
    if snapshot.get('include_cover_letter'):
        settings = get_application_profile(store, scope)
        if (get_policy(store, scope).mode != 'legacy' or settings.get('cover_letters') is False
                or settings.get('cover_letter_voice') != snapshot.get('cover_letter_voice')):
            return True
    for key in ('resume_base', 'cover_letter_base'):
        source = snapshot.get(key) or {}
        if source.get('material_id'):
            current = store.get(scope, 'writing_material', source['material_id'])
            if not current or current['version'] != source.get('version'):
                return True
        elif key == 'resume_base' and source.get('source_kind') == 'uploaded_resume':
            latest = store.all(scope, 'document')[:1]
            if not latest or source.get('source_id') != 'document:' + latest[0]['id']:
                return True
    job = snapshot.get('job', {})
    current = store.get(scope, 'job', job.get('id', ''))
    if current:
        return (current.get('review_status') == 'blocked'
                or any(job.get(k) != current.get(k) for k in ('title', 'company', 'url'))
                or job.get('description') != (current.get('posting_text') or current.get('description')))
    return False


def select_material(store, scope, kind, selected_id=None, job=None, materials=None):
    rows = [r for r in (materials if materials is not None else list_materials(store, scope)) if r['kind'] == kind]
    if selected_id:
        selected = next((r for r in rows if r['id'] == selected_id), None)
        if not selected:
            raise ValueError('Selected material was not found or has the wrong kind')
        return selected
    if not rows:
        return None
    words = set(re.findall(r'\w+', (job or {}).get('title', '').casefold()))
    # A transparent default, not a claim of semantic fit. Users may choose a base.
    return max(rows, key=lambda r: (len(words & set(re.findall(r'\w+', r.get('role_family', '').casefold()))), r.get('updated_at', '')))


def writing_snapshot(store, scope, job, *, resume_variant_id=None, cover_letter_base_id=None,
                     include_cover_letter=True, company_report=None, source_snapshot=None, prefer_upload=False):
    if not isinstance(job, dict) or not all(isinstance(job.get(k), str) and job[k].strip() for k in ('id', 'title', 'company')):
        raise ValueError('Writing requires a selected job with a readable description')
    store.assert_job_usable(scope, job)
    posting_text = job.get('posting_text') or job.get('description', '')
    if not isinstance(posting_text, str) or not posting_text.strip():
        raise ValueError('Writing requires a selected job with a readable description')
    if job.get('availability') in ('closed', 'unreadable'):
        raise ValueError('Writing cannot start for a closed or unreadable posting')
    inputs = source_snapshot if source_snapshot is not None else material_sources_snapshot(store, scope)
    documents = inputs['documents'][:1]
    base = None
    if resume_variant_id or not (prefer_upload and documents):
        base = select_material(store, scope, 'resume_variant', resume_variant_id, job, inputs['materials'])
    if not base and not documents:
        raise ValueError('Upload a resume or create a resume variant before preparing drafts')
    if base:
        resume = {'source_id': 'material:' + base['revision_id'], 'text': base['text'], 'name': base['name'],
                  'version': base['version'], 'material_id': base['id'], 'source_kind': 'user_resume_variant'}
    else:
        document = documents[0]
        resume = document_source(document)
    settings = get_application_profile(store, scope)
    include_cover_letter = (include_cover_letter and get_policy(store, scope).mode == 'legacy'
                            and settings.get('cover_letters') is not False)
    letter = select_material(store, scope, 'cover_letter_base', cover_letter_base_id, job, inputs['materials']) if include_cover_letter else None
    cover = ({'source_id': 'material:' + letter['revision_id'], 'text': letter['text'], 'name': letter['name'],
              'version': letter['version'], 'material_id': letter['id'], 'source_kind': 'user_cover_letter_base'} if letter else None)
    sources = {resume['source_id']: resume}
    for doc in documents:
        sources['document:' + doc['id']] = document_source(doc)
    if cover:
        sources[cover['source_id']] = cover
    job_sid = 'job:' + _fingerprint([job['id'], posting_text])[:24]
    sources[job_sid] = {'source_id': job_sid, 'source_kind': 'job_description', 'name': job['title'],
                        'text': f"Role: {job['title']}\nEmployer: {job['company']}\n{posting_text}", 'url': job.get('url')}
    company_sources = []
    if company_report and company_report.get('job_id') == job['id'] and company_report.get('company') == job['company']:
        for finding in company_report.get('findings', [])[:5]:
            for citation in finding.get('citations', [])[:3]:
                if not citation.get('quote') or not citation.get('source_id'):
                    continue
                sid = 'company:' + _fingerprint([citation['source_id'], citation['quote']])[:24]
                item = {'source_id': sid, 'text': citation['quote'], 'name': citation.get('title', job['company']),
                        'source_kind': 'company_evidence', 'url': citation.get('url'), 'observed_at': citation.get('fetched_at')}
                sources[sid] = item
                company_sources.append(sid)
    # Exclude incidental assessment dates from work identity, retain the actual job content.
    selected_job = {k: job.get(k) for k in ('id', 'title', 'company', 'url', 'company_url', 'location', 'source_observed_at')}
    selected_job.update({k: job[k] for k in ('fit_tier', 'stretch_evidence', 'stretch_gaps') if k in job})
    selected_job.update(description=posting_text, discovery_summary=job.get('description'),
                        review_notes=job.get('review_notes', []),
                        description_basis='inspected_posting' if job.get('posting_text') else 'saved_job_description')
    return {'job': selected_job, 'resume_base': resume, 'cover_letter_base': cover,
            'sources': sources, 'include_cover_letter': include_cover_letter,
            'cover_letter_voice': settings.get('cover_letter_voice') if include_cover_letter else None,
            'company_evidence_ids': company_sources, 'harness_version': HARNESS_VERSION}


def enqueue_writing(store, scope, job, *, resume_variant_id=None, cover_letter_base_id=None,
                    include_cover_letter=True, company_report=None, parent_run_id=None,
                    campaign_id=None, create=True, source_snapshot=None, structured=False, tailor_resume=None):
    if tailor_resume is not None and company_report is None and campaign_id is None and source_snapshot is None:
        company_report = next((
            run['report'] for run in store.runs(scope)
            if run.get('agent') == 'company' and run.get('status') == 'completed'
            and run.get('review_status') != 'blocked' and run.get('report')
            and run['report'].get('job_id') == job['id']
            and run['report'].get('company') == job['company']
        ), None)
    snapshot = writing_snapshot(store, scope, job, resume_variant_id=resume_variant_id,
        cover_letter_base_id=cover_letter_base_id, include_cover_letter=include_cover_letter,
        company_report=company_report, source_snapshot=source_snapshot, prefer_upload=tailor_resume is not None)
    if tailor_resume is not None:
        snapshot['document_format'] = 'tailored_materials'
        snapshot['harness_version'] = 'writing-v0.5-single-pass-base'
        snapshot['tailor_resume'] = tailor_resume
    elif structured:
        snapshot['document_format']='structured_v2'
        snapshot['harness_version']='writing-v0.2'
    fingerprint_snapshot = json.loads(json.dumps(snapshot))
    fingerprint_snapshot['job'].pop('source_observed_at', None)
    for source in fingerprint_snapshot['sources'].values():
        source.pop('observed_at', None)
    fingerprint = _fingerprint(fingerprint_snapshot)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute("""SELECT id FROM runs WHERE scope=? AND status IN ('queued','running','completed')
            AND json_extract(payload,'$.agent')='writing' AND json_extract(payload,'$.writing_fingerprint')=?
            ORDER BY created_at DESC LIMIT 1""", (scope, fingerprint)).fetchone()
        if existing:
            return existing['id']
        if not create:
            return None
        rid = ident()
        payload = {'document_format': snapshot.get('document_format', 'legacy_edits'), 'agent': 'writing', 'result_type': 'writing', 'mode': 'anthropic', 'source': 'web',
                   'snapshot': snapshot, 'job': snapshot['job'], 'writing_fingerprint': fingerprint,
                   'harness_version': snapshot['harness_version'], 'parent_run_id': parent_run_id, 'campaign_id': campaign_id,
                   'summary': 'Waiting to prepare reviewable application drafts', 'jobs': [], 'assessments': []}
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (rid, scope, 'queued', json.dumps(payload), now()))
        return rid
