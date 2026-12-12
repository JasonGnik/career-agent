"""Grade frozen materials; the source run is read-only in the standalone CLI."""
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing

from ..job_identity import canonical_posting
from ..profile_import import _read_document
from ..rubrics.fit import active_facts, fit_for, form_topics
from ..rubrics.grader import grade, same_text
from ..rubrics.catalog import RUBRIC, RubricInputError, digest
from ..rubrics.posting import posting_rubric, description_hash
from ..tailoring import qualification_facts
from ..tailoring_render import resume_text
from . import SCOPE
from ..file_io import write_json
from .materials import read_bytes, table


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def load_profile(run, inputs=None):
    from .runner import input_documents, preferred_samples
    snapshot = read(run / 'ingest.json') if (run / 'ingest.json').exists() else {}
    original = ''
    samples = snapshot.get('voice_samples', [])
    if inputs:
        resumes, files = input_documents(inputs)
        preferred = preferred_samples(inputs, files)
        samples = [dict(file=p.name, preferred=p.name in preferred,
                        excerpt=_read_document(read_bytes(p), p.suffix, 'voice')[:2000]) for p in files]
        if resumes:
            p = resumes[0]
            content = read_bytes(p)
            extracted = _read_document(content, p.suffix, 'resume')
            # Preserve tabs, columns and blank lines in a plain-text source.
            original = content.decode('utf-8-sig') if p.suffix == '.txt' else extracted
    database = run / 'data' / 'application.db'
    if database.is_file():
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            raw = [dict(r, value=json.loads(r['value'])) for r in db.execute(
                'SELECT * FROM profile_facts WHERE scope=? ORDER BY created_at, rowid', (SCOPE,))]
            if not original:
                doc_id = (snapshot.get('document') or {}).get('id')
                docs = db.execute("SELECT id,payload FROM records WHERE scope=? AND kind='document'", (SCOPE,))
                candidates = [json.loads(r['payload']) for r in docs if not doc_id or r['id'] == doc_id]
                if len(candidates) == 1:
                    record = candidates[0]
                    original = record.get('text', '')
                    upload = (record.get('original_file') or {}).get('storage_key') or ''
                    if upload.endswith('.txt') and Path(upload).name == upload:
                        path = database.parent / 'uploads' / upload
                        if path.is_file() and not path.is_symlink():
                            original = read_bytes(path).decode('utf-8-sig')
    elif 'facts' in snapshot:
        raw = snapshot['facts']
    else:
        raise RubricInputError('No saved profile fact ledger or ingest facts')
    qualifications = qualification_facts(raw)
    facts = list(qualifications.values())
    for fact in active_facts(raw):
        if fact['id'] not in qualifications and form_topics(fact):
            facts.append({k: fact[k] for k in ('id', 'key', 'value', 'quote')} | {'fit_only': True})
    return original, facts, samples


def resume_baseline(folder, original):
    path = folder / 'base-resume.txt'
    if path.is_file() and (text := path.read_text(encoding='utf-8')).strip():
        return 'base-resume', text
    snapshot = folder / 'resume.json'
    if snapshot.is_file():
        lines = [line for line in read(snapshot).get('base_lines', []) if line['grounded']]
        if lines:
            return 'base-resume', resume_text(lines)
    if original.strip():
        return 'original-resume', original
    raise RubricInputError('No rendered base or original resume available. Supply --inputs.')


def variants(folder, original):
    baseline, text = resume_baseline(folder, original)
    docs = {baseline: ('resume', text)}
    for path in sorted(folder.glob('*.txt')):
        tokens = re.split('[-_.]', path.stem.lower())
        kind = next((k for k in ('resume', 'cover') if k in tokens), None)
        if kind and path.name != 'base-resume.txt':
            if path.stem == 'original-resume':
                raise RubricInputError('Reserved variant name original-resume')
            docs[path.stem] = (kind, path.read_text(encoding='utf-8'))
    for kind in ('resume', 'cover'):
        path = folder / (kind + '.json')
        if kind not in docs and path.exists():
            data = read(path)
            if kind == 'cover':
                docs[kind] = (kind, data['text'] or '')
            else:
                docs[kind] = (kind, resume_text(data['lines']))
    return baseline, docs


def posting_job(folder):
    job = read(folder / 'posting.json')
    job['identity'] = str(job.get('identity') or canonical_posting(job.get('url') or '') or job['id'])
    if not job.get('description', '').strip():
        raise RubricInputError('Missing posting description')
    return job


def frozen_criteria(folder, fingerprint):
    # Selection may freeze the denominator. Its document scores are private to the gate.
    for name in ('gate.json', 'rubric.json'):
        source = folder / name
        if source.is_file():
            prior = read(source)
            if (prior.get('version') in {'rubric.v1', 'rubric.v2', RUBRIC} and prior.get('description_sha256') == fingerprint
                    and prior.get('criteria') is not None):
                return prior['criteria']
    return None


def reuse_eval_baseline(kind, text, original):
    return kind == 'resume' and same_text(text, original)


def context_hashes(profile, job):
    original, facts, samples = profile
    # Fact IDs can change after reimport. Compare the actual qualification evidence.
    evidence = sorted(digest([f['key'], f['value'], f['quote']]) for f in facts)
    common = [original, evidence, job.get('title'), job.get('company')]
    cover = [*common, samples]
    if job.get('company_aliases'):
        cover.append(job['company_aliases'])
    return {'resume': digest(common), 'cover': digest(cover)}


def baseline_key(job, text, facts):
    context = [job.get(k) for k in ('identity', 'title', 'company', 'company_aliases', 'description')]
    return digest([RUBRIC, context, text.rstrip('\n'), active_facts(facts)])


def grade_posting(store, folder, dest, cache, profile, frozen=None, baselines=None, *, force_regrade=False):
    original, facts, samples = profile
    job = posting_job(folder)
    baseline, docs = variants(folder, original)
    original = docs[baseline][1]
    key = baseline_key(job, original, facts)
    fingerprint = description_hash(job['description'])
    if frozen is None:
        frozen = frozen_criteria(folder, fingerprint)
    result = dict(version=RUBRIC, identity=job['identity'], folder=folder.name,
                  description_sha256=fingerprint, baseline=baseline, baseline_key=key,
                  extraction_cost_usd=0., documents={}, status='partial')
    result['posting'] = {k: job[k] for k in ('title', 'company', 'url') if k in job}
    resume_path = folder / 'resume.json'
    if resume_path.is_file():
        resume = read(resume_path)
        if 'diff' in resume and 'summary' in resume:
            result['edits'] = dict(changed=resume['summary'].get('reworded', 0),
                blocked=sum(any(a['verdict'] != 'supported' for a in row.get('attempts', [])) for row in resume['diff']),
                reverted=sum(row.get('verdict') == 'reverted' for row in resume['diff']))
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / 'rubric.json'
    write_json(path, result)
    criteria, cost = posting_rubric(store, cache, job['description'], job['identity'], frozen)
    result.update(criteria=criteria, fit=fit_for(criteria, facts), extraction_cost_usd=cost)
    write_json(path, result)
    hashes = context_hashes((original, facts, samples), job)
    for name, (kind, text) in docs.items():
        if text.strip():
            prior = baselines.get(key) if name == baseline and baselines is not None else result['documents'].get(baseline)
            doc = grade(store, kind, text, original, job, criteria, facts, samples,
                        prior_grade=prior, force_regrade=force_regrade)
            if name == baseline and baselines is not None:
                baselines[key] = doc
        else:
            doc = {'kind': kind, 'status': 'omitted'}
        result['documents'][name] = {**doc, 'basis_hash': hashes[kind], 'document_hash': digest(text)}
        write_json(path, result)
    result['status'] = ('incomplete' if any(d.get('status') == 'incomplete' for d in result['documents'].values())
                        else 'complete')
    write_json(path, result)
    return result


def score_text(doc):
    if 'earned' not in doc:
        return doc['status'].capitalize()
    return f"{doc['earned']}/{doc['possible']} ({doc['pct']:.1f}%)"


def write_report(out, results, usage):
    parts = ['# Writing rubric report',
             f"Whole ledger spend ${usage['actual']:.6f}, held ${usage['held']:.6f}.",
             table(['Posting', 'Document', 'Rubric', 'Earned/possible (%)', 'Grading USD'], (
                 [r['identity'], name, r['version'], score_text(doc),
                  f"{doc.get('cost_usd', 0):.6f}"] for r in results for name, doc in r['documents'].items()))]
    for result in results:
        parts.extend([f"## {result['folder']} ({result['status']})",
                      f"Posting extraction this pass ${result['extraction_cost_usd']:.6f}."])
        if fit := result.get('fit'):
            skills = fit['supported_skills'] + fit['unsupported_skills']
            parts.append(f"FIT: {fit['supported_skills']}/{skills} skill must-haves backed. "
                         f"Logistics: {fit['logistics_answered']} answered, {fit['logistics_missing']} missing.")
        if baseline := result.get('baseline'):
            label = 'rendered untouched base' if baseline == 'base-resume' else 'original source text'
            parts.append(f'Resume baseline is {baseline} ({label}).')
        parts.append(table(['Title', 'Employer', 'Source URL'], [
            [result['posting'].get(k, '') for k in ('title', 'company', 'url')]]))
        if edits := result.get('edits'):
            parts.append(f"Tailoring reworded {edits['changed']} lines. Claim checks blocked proposals on "
                         f"{edits['blocked']} lines and reverted {edits['reverted']}.")
        for name, doc in result['documents'].items():
            if 'items' in doc:
                parts.extend([f'### {name}', table(['Item', 'Criterion', 'Posting quote', 'Method', 'Level × weight',
                        'Earned/possible', 'Verdict', 'Document quote', 'Fact IDs', 'Flags'], (
                    [r['id'], r['title'], r.get('posting_quote', ''), r['method'], f"{r['points']} × {r['weight']}",
                     f"{r['earned']}/{r['possible']}", r['verdict'], r['evidence'], ', '.join(r['fact_ids']),
                     ', '.join(r['flags'])] for r in doc['items']))])
    (out / 'rubric-report.md').write_text('\n\n'.join(parts) + '\n', encoding='utf-8')
