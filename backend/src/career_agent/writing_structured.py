"""Bounded drafting -> independent review -> optional revision -> PDF artifacts."""
from datetime import date
import json
import difflib
import time
from pathlib import Path
from .providers import create_provider
from .store import now
from .writing import LETTER_STYLE, checked_citations
from .writing_store import writing_evidence
from .writing_documents import (
    Documents, Review, TailoredMaterials, document_text, render_documents,
    validate_documents, validate_tailored_materials,
)

ROOT=Path(__file__).resolve().parents[3]


class IncompleteStructuredResponse(ValueError):
    """The model returned no complete proposal for the requested output tool."""


def structured_result(store, scope, run_id, provider, tool, context, system, stage, output_limit):
    """Force a single named output and keep the tool call in the existing writing trace."""
    system = f"Today's date is {date.today().isoformat()}. Dates up to today are past or current, not future. Use it when assessing dates and tenure.\n{system}"
    content = json.dumps(context, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    reply = provider.generate([{'role': 'user', 'content': content}], [tool], system,
                              stage=stage, output_limit=output_limit)
    calls = [b for b in reply.blocks if b.get('type') == 'tool_use' and b.get('name') == tool['name']]
    if reply.stop_reason == 'max_tokens':
        raise IncompleteStructuredResponse(f"{tool['name']} reached max_tokens ({output_limit}).")
    if len(calls) != 1:
        raise IncompleteStructuredResponse(f"Expected one {tool['name']} tool call, received {len(calls)}.")
    store.event(scope, run_id, 'tool_started', {'tool': tool['name'], 'tool_call_id': calls[0]['id'], 'stage': stage})
    return calls[0]['input']


def execute_structured_writing(store,run,provider=None):
    scope,rid,payload=run['scope'],run['id'],run['payload']
    snapshot=payload['snapshot'];start=time.monotonic();draft=None;review=None;manifest=None
    tailored = payload.get('document_format') == 'tailored_materials'
    schema = TailoredMaterials if tailored else Documents
    base_edit = bool(tailored and snapshot.get('cover_letter_base') and not snapshot.get('tailor_resume'))
    review_result = {'status': 'not_run', 'reason': 'Single-pass base-letter adaptation'} if base_edit else None

    def validate(raw):
        if tailored:
            result = validate_tailored_materials(raw, snapshot)
            # Actual PDF pagination below enforces one page; word count is guidance.
            return result
        documents = validate_documents(raw, snapshot)
        resume, _ = document_text(documents)
        return documents, resume, [{
            'document': 'resume', 'before': snapshot['resume_base']['text'],
            'after': resume, 'reason': documents.summary, 'citations': [],
        }]

    def call(schema,name,context,system,stage):
        tool={'name':name,'description':'Return the requested structured result.','input_schema':schema.model_json_schema()}
        if base_edit and fragmented_base:
            tool['input_schema']['properties'].pop('cover_letter_edits', None)
        return structured_result(store, scope, rid, provider, tool, context, system, stage,
                                 2500 if stage == 'writing_review' else 4000 if base_edit else 6000)
    try:
        store.assert_job_usable(scope,snapshot['job'])
        if tailored and not snapshot['include_cover_letter'] and not snapshot['tailor_resume']:
            base = snapshot['resume_base']
            report = {
                'status': 'draft_ready', 'job_id': snapshot['job']['id'],
                'resume_text': base['text'], 'base_resume_text': base['text'],
                'resume_base': {key: value for key, value in base.items() if key != 'text'},
                'cover_letter_text': None, 'base_cover_letter_text': None,
                'changes': [], 'unknowns': [], 'no_resume_changes': True,
                'review_required': True, 'summary': 'Base resume ready for review.',
            }
            store.finish(scope, rid, 'completed', {
                'writing_report': report, 'summary': report['summary'], 'finished_at': now(),
                'evaluation': {'editorial_review': 'skipped_no_drafting_requested'},
            })
            remember_writing(store,scope,rid,snapshot['job']['id'],report['summary'],'completed')
            store.event(scope, rid, 'run_finished', {'cost': store.run_cost(scope, rid), 'artifacts_created': False})
            return

        provider = provider or create_provider(store, scope, rid, model_key='CAREER_WRITING_MODEL')
        from .harness_contracts import record_contract
        record_contract(store,scope,rid,'writing',base_edit=base_edit,model=getattr(provider,'model','test'))
        base_text = (snapshot.get('cover_letter_base') or {}).get('text', '')
        lines = [line.strip() for line in base_text.splitlines() if line.strip()]
        fragmented_base = len(lines) > 30 and sum(len(line.split()) <= 2 for line in lines) / len(lines) > .7
        sources = {
            sid: {**{key: value for key, value in source.items() if key != 'text' or tailored and not base_edit or base_edit and sid==(snapshot.get('cover_letter_base') or {}).get('source_id')},
                  'evidence': writing_evidence(source)}
            for sid, source in snapshot['sources'].items()
        }
        context = {
            'today_utc': now()[:10], 'job': snapshot['job'], 'sources': sources,
            'include_cover_letter': snapshot['include_cover_letter'],
        }
        if base_edit and fragmented_base:
            context['readable_base_letter'] = ' '.join(base_text.split())
            sources[snapshot['cover_letter_base']['source_id']].pop('text', None)
        if tailored:
            context.update(
                tailor_resume=snapshot['tailor_resume'],
                resume_source_id=snapshot['resume_base']['source_id'],
                cover_letter_voice_source_id=(snapshot.get('cover_letter_base') or {}).get('source_id'),
            )
        if payload.get('editorial_feedback'):
            context['editorial_feedback'] = payload['editorial_feedback']
            context['previous_draft'] = payload['previous_draft']
            store.event(scope, rid, 'editorial_feedback', {
                'feedback': payload['editorial_feedback'], 'parent_run_id': payload.get('parent_run_id'),
            })
        prompt_file = 'tailoring-system.md' if tailored else 'structured-system.md'
        if base_edit:
            prompt_file = 'base-letter-system.md'
        system = (ROOT / 'agents/writing' / prompt_file).read_text(encoding='utf-8')
        if snapshot.get('cover_letter_voice'):
            system += LETTER_STYLE
            context['cover_letter_voice'] = snapshot['cover_letter_voice']
        if base_edit and fragmented_base:
            system += '\nThe PDF extraction has word-per-line whitespace. Use readable_base_letter for wording and output cover_letter paragraphs, not anchored edits. Preserve the core wording and factual content, changing employer/role references as needed. Omit the existing greeting/signature because the renderer supplies them. Cite the original evidence IDs.\n'
        guidance = 'examples.md' if tailored else 'skills/SKILL.md'
        if not base_edit:
            system += '\n' + (ROOT / 'agents/writing' / guidance).read_text(encoding='utf-8')
        store.event(scope, rid, 'run_started', {
            'agent': 'writing', 'harness_version': snapshot.get('harness_version', 'writing-v0.2'),
            'max_draft_attempts': 2, 'max_editorial_revisions': 0 if base_edit else 1,
        })
        store.event(scope, rid, 'context', {
            'source_ids': list(sources),
            'skills_loaded': ['application-writing'] if not tailored else [],
            'guidance_file': prompt_file if base_edit else guidance,
            'model': getattr(provider, 'model', 'test'),
        })
        store.event(scope,rid,'retrieval_gate',{'decision':'skip','reason':'Frozen resume, job and supplied evidence are sufficient for this document pair; no biography inferred from memories.'})
        for attempt in range(2):
            raw=call(schema,'submit_documents',context,system,'structured_writing')
            try:
                draft, resume, changes = validate(raw)
                break
            except ValueError as exc:
                store.event(scope,rid,'validation_failed',{'error':str(exc),'attempt':attempt+1})
                if attempt:raise
                context['validation_feedback']=str(exc);context['previous_draft']=raw
                if 'Citations must use an exact quote' in str(exc) or 'Cite a contextual phrase' in str(exc):
                    context['validation_feedback'] += ' Use source_id and evidence_id copied exactly from the supplied evidence list. Do not replace evidence IDs with retyped quotes or invent IDs. Preserve supported wording.'
                if 'Candidate qualifications require resume evidence' in str(exc):
                    context['validation_feedback'] += (' Repair the cited paragraph: add an existing resume evidence citation that actually supports the experience claim, or remove that claim. A motivation paragraph can state interest in the employer without saying its requirements match work you have done. Changing claim_type alone does not fix missing evidence. Preserve the other valid paragraphs.')
        if base_edit:
            store.event(scope, rid, 'editorial_review_skipped', review_result)
        else:
            review_system = (ROOT / 'agents/writing/review-system.md').read_text(encoding='utf-8')
            if tailored:
                review_system += (
                    '\nReview only proposed resume replacements and the letter. '
                    'Compare each replacement with the original and flag edits that weaken it or change its meaning. '
                    'Check whether the letter adds a relevant method, decision, or implication beyond the resume. '
                    'Treat unsupported ownership, results, motivations, and negative claims as factual issues. '
                    'When no resume edits are proposed, accept the original resume as the baseline.'
                )
            for revision in range(2):
                review = Review.model_validate(call(Review, 'assess_documents', {
                    'today_utc': now()[:10], 'job': snapshot['job'], 'sources': snapshot['sources'],
                    'documents': draft.model_dump(), 'resume_source_id': snapshot['resume_base']['source_id'],
                }, review_system, 'writing_review'))
                store.event(scope, rid, 'editorial_review', {'revision': revision, **review.model_dump()})
                passed = review.factual_pass and review.ready_for_user_review and not any(
                    issue.severity in ('blocker', 'major') for issue in review.issues
                )
                if passed:
                    break
                if revision:
                    raise ValueError('Draft still has factual or major editorial issues after one revision')
                draft, resume, changes = validate(call(
                    schema, 'submit_documents',
                    {**context, 'previous_draft': draft.model_dump(), 'review': review.model_dump()},
                    system, 'writing_revision',
                ))
            review_result = review.model_dump()
        if payload.get('render_artifacts', True) and (not tailored or draft.cover_letter or changes):
            manifest = render_documents(store.app_path.parent, rid, snapshot['job'], draft, review_result, snapshot,
                                        tailored_resume_text=resume if tailored and changes else None)
        base = snapshot['resume_base']
        base_letter = snapshot.get('cover_letter_base')
        letter = '\n\n'.join(paragraph.text for paragraph in draft.cover_letter) or None
        if letter:
            changes.append({
                'document': 'cover_letter', 'before': (base_letter or {}).get('text', ''),
                'after': letter, 'reason': 'Tailored to the selected role.',
                'citations': checked_citations(
                    [citation for paragraph in draft.cover_letter for citation in paragraph.citations],
                    snapshot['sources'], basis='any',
                ),
            })
        report = {
            'status': 'draft_ready', 'job_id': snapshot['job']['id'], 'resume_text': resume,
            'cover_letter_text': letter, 'summary': draft.summary, 'review_required': True,
            'structured_documents': draft.model_dump(), 'editorial_review': review_result,
            'artifacts': manifest, 'base_resume_text': base['text'],
            'base_cover_letter_text': (base_letter or {}).get('text'),
            'resume_base': {key: value for key, value in base.items() if key != 'text'},
            'changes': changes, 'no_resume_changes': resume == base['text'],
            'diffs': {'resume': '\n'.join(difflib.unified_diff(base['text'].splitlines(), resume.splitlines())),
                      'cover_letter': '\n'.join(difflib.unified_diff((base_letter or {}).get('text','').splitlines(), (letter or '').splitlines(),fromfile='base-cover-letter',tofile='adapted-cover-letter'))},
            'cover_letter_edit_volume': letter_edit_volume((base_letter or {}).get('text',''),letter or ''),
            'unknowns': ['Confirm wording and inspect the exported layout before use.'],
            'grounding': 'source_checks_only' if base_edit else 'source_checks_and_model_review',
        }
        store.finish(scope, rid, 'completed', {
            'writing_report': report, 'summary': draft.summary, 'finished_at': now(),
            'duration_ms': round((time.monotonic() - start) * 1000),
            'evaluation': {
                'source_checks': 'passed', 'editorial_review': 'not_run' if base_edit else 'passed_for_user_review',
                'visual_review': 'pending' if manifest else 'not_applicable',
                'application_upload': 'not_attempted',
            },
        })
        if manifest:
            store.event(scope, rid, 'artifacts_created', manifest)
        remember_writing(store,scope,rid,snapshot['job']['id'],draft.summary,'completed')
    except Exception as exc:
        store.finish(scope,rid,'partial',{'summary':'Structured writing stopped: '+str(exc)[:400],'writing_review':review.model_dump() if review else None,'structured_draft':draft.model_dump() if draft else None,'duration_ms':round((time.monotonic()-start)*1000)})
        store.event(scope,rid,'writing_error',{'type':type(exc).__name__,'message':str(exc)[:400]})
        remember_writing(store,scope,rid,snapshot['job']['id'],'Structured writing stopped: '+str(exc)[:400],'partial')
    store.event(scope,rid,'run_finished',{'cost':store.run_cost(scope,rid),'artifacts_created':manifest is not None})


def letter_edit_volume(before,after):
    original,adapted=before.split(),after.split()
    matcher=difflib.SequenceMatcher(a=original,b=adapted,autojunk=False)
    unchanged=sum(block.size for block in matcher.get_matching_blocks())
    changed=max(len(original),len(adapted))-unchanged
    fraction=changed/max(1,len(original),len(adapted))
    return {'original_words':len(original),'adapted_words':len(adapted),'unchanged_words':unchanged,
            'changed_fraction':round(fraction,3),'substantial_rewrite':bool(original and fraction>.4)}


def remember_writing(store,scope,rid,job_id,summary,status):
    try:
        store.episode(scope,rid,summary,{'run_id':rid,'job_id':job_id,'status':status},agent='writing')
        from .consolidation import record_run_memory
        record_run_memory(store,scope,'writing',rid)
    except Exception as exc:
        store.event(scope,rid,'memory_compaction_error',{'agent':'writing','type':type(exc).__name__,'message':str(exc)[:300]})
