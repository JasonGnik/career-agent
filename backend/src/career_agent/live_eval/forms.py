"""Measure deterministic fill coverage without a browser or sending answers to an employer."""
from collections import Counter

import httpx

from ..relevance import QUEUE_TIERS
from .. import ats_forms
from ..application_platforms import platform_for
from ..ats_drafting import draft_evidence, draft_form
from ..ats_locations import posting_country
from ..ats_schema import parse_posting, required_groups
from ..profile_projection import project_application


def inspect(job, profile, evidence, files):
    platform = platform_for(job['url'])
    result = dict(platform=platform, url=job['url'], title=job['title'], supported=False)
    posting = parse_posting(job['url'])
    if not posting:
        return {**result, 'status': 'No public schema reader'}
    try:
        form = ats_forms.read_form(posting, get_only=True)
    except httpx.HTTPStatusError as exc:
        return {**result, 'status': f'GET returned HTTP {exc.response.status_code}'}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return {**result, 'status': f'Schema unavailable ({type(exc).__name__})'}
    draft = draft_form(form, profile, files, job={**job, 'country': posting_country(form)}, fact_evidence=evidence)
    visible = [f for f in form.fields if f.type != 'hidden']
    answered = {k for k, a in draft.answers.items() if a.value is not None and not a.needs_review and a.evidence}
    groups = required_groups(visible)
    missing = [next(f.label or f.id for f in visible if f.id in group) for group in groups if not group & answered]
    fields = [dict(id=f.id, label=f.label, required=f.required, answerable=f.id in answered,
                   group=f.alternative_group, reason=draft.answers[f.id].reason,
                   fact_ids=[e['id'] for e in draft.answers[f.id].evidence]) for f in visible]
    return {**result, 'status': 'Inspected' if visible else 'No visible fields', 'schema': form.model_dump(), 'fields': fields,
            'answered': len(answered), 'total': len(visible),
            'required_answered': sum(f.required and f.id in answered for f in visible),
            'required_total': sum(f.required for f in visible), 'required_groups': len(groups),
            'groups_answered': len(groups) - len(missing), 'missing': missing, 'supported': bool(visible) and not missing}


def dry_run(finder, imported):
    # Use the resolved ATS identity when an index hit and an employer URL describe one job.
    found = {h['identity']: h['observed'] for hits in finder['observations'].values() for h in hits}
    found.update(finder['verified'])
    platforms = Counter(platform_for(j['url']) for j in found.values())
    facts = imported['facts']
    profile = project_application(facts)
    resume_id = (imported['document'] or {}).get('id')
    evidence = draft_evidence(facts, profile, resume_id=resume_id)
    files = {'resume': 'Imported resume'} if evidence.get('document.resume') else {}
    jobs = {key: inspect(job, profile, evidence, files) for key, job in finder['verified'].items()
            if finder['judgments'].get(key, {}).get('tier') in QUEUE_TIERS}
    missing = Counter(label for j in jobs.values() for label in j.get('missing', []))
    return dict(found=len(found), platforms=platforms, jobs=jobs, relevant=len(jobs),
                supported=sum(j['supported'] for j in jobs.values()), missing_labels=dict(missing.most_common()))
