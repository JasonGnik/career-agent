import json
import pytest
from career_agent.applications import save_letter_settings
from career_agent.writing_documents import validate_documents, render_documents
from career_agent.writing_store import writing_snapshot, writing_evidence, enqueue_writing
from career_agent.writing import execute_writing
from career_agent.providers import ModelReply
from test_writing import setup, JOB


def sample(snapshot):
    source=snapshot['resume_base'];evidence=writing_evidence(source)
    def line(text, fragment):
        e=next(e for e in evidence if fragment in e['quote'])
        return {'text':text,'citations':[{'source_id':source['source_id'],'evidence_id':e['evidence_id']}]}
    return {'name':line('Jane Example','Jane Example'),'contact':line('jane@example.test','jane@example.test'),
      'sections':[{'title':'Experience','entries':[{'heading':line('Project Coordinator','Project Coordinator'),'detail':line('Acme - 2023–2025','Acme'),
      'bullets':[line('Led customer onboarding for 12 implementation projects.','12 implementation')]}]}],
      'cover_letter':[line('I led customer onboarding for 12 implementation projects.','12 implementation')], 'summary':'Prioritized implementation evidence.'}


def test_structured_artifacts_preserve_sources_and_reject_new_metrics(tmp_path):
    s=setup(tmp_path);snapshot=writing_snapshot(s,'one',JOB);raw=sample(snapshot)
    doc=validate_documents(raw,snapshot)
    manifest=render_documents(tmp_path,'run-one',JOB,doc,{},snapshot)
    assert manifest['status']=='pending_user_review'
    assert set(manifest['documents'])=={'resume','cover_letter'}
    assert all(x['pages']==1 for x in manifest['documents'].values())
    with pytest.raises(FileExistsError):render_documents(tmp_path,'run-one',JOB,doc,{},snapshot)
    raw['sections'][0]['entries'][0]['bullets'][0]['text']='Led 99 implementation projects.'
    with pytest.raises(ValueError,match='numbers'):validate_documents(raw,snapshot)


def test_structured_review_blocks_artifacts_after_one_revision(tmp_path):
    s=setup(tmp_path);rid=enqueue_writing(s,'one',JOB,structured=True)
    row=next(r for r in s.runs('one') if r['id']==rid);raw=sample(row['snapshot'])
    review={'factual_pass':False,'ready_for_user_review':False,'assessment':{'clarity':'Clear but unsupported'},'issues':[{'location':'resume','severity':'blocker','problem':'unsupported','evidence':'source mismatch','improvement':'remove claim'}]}
    class Model:
        def __init__(self):self.calls=0
        def generate(self,messages,tools,system,**kwargs):
            self.calls+=1;name=tools[0]['name']
            return ModelReply([{'type':'tool_use','id':str(self.calls),'name':name,'input':review if name=='assess_documents' else raw}])
    m=Model();execute_writing(s,{'id':rid,'scope':'one','payload':row},m)
    result=next(r for r in s.runs('one') if r['id']==rid)
    assert result['status']=='partial' and m.calls==4
    assert not (tmp_path/'materials').exists()


def test_success_reviews_fresh_context_and_preserves_base(tmp_path):
    s=setup(tmp_path);rid=enqueue_writing(s,'one',JOB,structured=True)
    row=next(r for r in s.runs('one') if r['id']==rid);raw=sample(row['snapshot'])
    original=s.get('one','document','resume')['text']
    class Model:
        def generate(self,messages,tools,system,**kwargs):
            assert len(messages)==1
            context=json.loads(messages[0]['content']);name=tools[0]['name']
            assert 'sources' in context
            if name=='assess_documents':
                assert 'documents' in context and 'previous_draft' not in context
                output={'factual_pass':True,'ready_for_user_review':True,'assessment':{'clarity':'Concrete and direct'},'issues':[]}
            else:output=raw
            return ModelReply([{'type':'tool_use','id':name,'name':name,'input':output}])
    execute_writing(s,{'id':rid,'scope':'one','payload':row},Model())
    result=next(r for r in s.runs('one') if r['id']==rid)
    assert result['status']=='completed'
    assert result['writing_report']['artifacts']['status']=='pending_user_review'
    assert result['evaluation']['visual_review']=='pending'
    assert s.get('one','document','resume')['text']==original


def test_writer_model_override_uses_verified_sonnet_rates(tmp_path,monkeypatch):
    from types import SimpleNamespace as NS
    from test_tracing import configure,response
    from career_agent.providers import AnthropicProvider
    configure(monkeypatch,tmp_path)
    monkeypatch.setenv('CAREER_WRITING_MODEL','claude-sonnet-4-6')
    monkeypatch.setenv('CAREER_INPUT_USD_PER_MTOK','0.1')
    monkeypatch.setenv('CAREER_OUTPUT_USD_PER_MTOK','0.5')
    monkeypatch.setattr('anthropic.Anthropic',lambda **kw:NS(messages=NS(count_tokens=lambda **kw:NS(input_tokens=100),create=lambda **kw:response([{'type':'tool_use','id':'draft','name':'submit_documents','input':{}}]))))
    s=setup(tmp_path);s.start_experiment_budget(1)
    p=AnthropicProvider(s,'one','run',model_key='CAREER_WRITING_MODEL')
    p.generate([{'role':'user','content':'test'}],[{'name':'submit_documents','input_schema':{'type':'object'}}],'test',stage='structured_writing',output_limit=6000)
    usage=next(e['payload'] for e in s.events('one','run') if e['kind']=='usage')
    assert usage['input_usd_per_mtok']==3 and usage['output_usd_per_mtok']==15
    assert usage['estimated_usd']==pytest.approx(.0006)


def test_cover_letter_default_preserves_resume_and_only_renders_letter(tmp_path):
    store = setup(tmp_path)
    run_id = enqueue_writing(store, 'one', JOB, tailor_resume=False)
    row = next(run for run in store.runs('one') if run['id'] == run_id)
    snapshot = row['snapshot']
    raw = sample(snapshot)
    raw.pop('sections')

    class Model:
        def generate(self, messages, tools, system, **kwargs):
            context = json.loads(messages[0]['content'])
            source_id = snapshot['resume_base']['source_id']
            assert context['sources'][source_id]['text'] == snapshot['resume_base']['text']
            name = tools[0]['name']
            if name == 'submit_documents':
                assert context['tailor_resume'] is False
                assert 'synthetic examples' in system
                result = raw
            else:
                assert 'resume_edits' in context['documents']
                result = {'factual_pass': True, 'ready_for_user_review': True, 'assessment': {}, 'issues': []}
            return ModelReply([{'type': 'tool_use', 'id': name, 'name': name, 'input': result}])

    execute_writing(store, {'id': run_id, 'scope': 'one', 'payload': row}, Model())
    result = next(run for run in store.runs('one') if run['id'] == run_id)
    assert result['status'] == 'completed'
    report = result['writing_report']
    assert report['resume_text'] == report['base_resume_text'] == snapshot['resume_base']['text']
    assert report['no_resume_changes']
    assert [change['document'] for change in report['changes']] == ['cover_letter']
    assert set(report['artifacts']['documents']) == {'cover_letter'}


def test_tailoring_requires_opt_in_and_produces_only_reviewable_replacements(tmp_path):
    from career_agent.writing_documents import validate_tailored_materials

    store = setup(tmp_path)
    snapshot = writing_snapshot(store, 'one', JOB, include_cover_letter=False)
    source = snapshot['resume_base']
    evidence = next(item for item in writing_evidence(source) if '12 implementation' in item['quote'])
    edit = {
        'before': evidence['quote'],
        'after': 'Led onboarding for customers across 12 implementation projects.',
        'reason': 'Makes the project scope clearer for the onboarding requirement.',
        'citations': [{'source_id': source['source_id'], 'evidence_id': evidence['evidence_id']}],
    }
    raw = {'summary': 'One wording proposal.', 'resume_edits': [edit]}
    with pytest.raises(ValueError, match='explicit tailoring'):
        validate_tailored_materials(raw, {**snapshot, 'tailor_resume': False})

    _, preview, changes = validate_tailored_materials(raw, {**snapshot, 'tailor_resume': True})
    assert preview == source['text'].replace(edit['before'], edit['after'])
    assert changes[0]['before'] == edit['before']
    assert changes[0]['citations'][0]['quote'] == evidence['quote']
    assert store.get('one', 'document', 'resume')['text'] == source['text']


def test_base_resume_only_completes_without_a_model(tmp_path, monkeypatch):
    store = setup(tmp_path)
    run_id = enqueue_writing(store, 'one', JOB, include_cover_letter=False, tailor_resume=False)
    row = next(run for run in store.runs('one') if run['id'] == run_id)

    def reject_provider(*args, **kwargs):
        pytest.fail('Base resume reuse should not create a model provider')

    monkeypatch.setattr('career_agent.writing_structured.create_provider', reject_provider)
    execute_writing(store, {'id': run_id, 'scope': 'one', 'payload': row})
    result = next(run for run in store.runs('one') if run['id'] == run_id)
    assert result['status'] == 'completed'
    assert result['writing_report']['no_resume_changes']
    assert result['writing_report']['cover_letter_text'] is None


def test_letter_accepts_contact_separator_without_accepting_changed_details(tmp_path):
    from career_agent.writing_documents import validate_tailored_materials

    store = setup(tmp_path)
    document = store.get('one', 'document', 'resume')
    document['text'] = document['text'].replace('Jane Example\njane@example.test', 'Jane Example (555)-123-4567\n● jane@example.test')
    store.put('one', 'document', 'resume', document)
    snapshot = {**writing_snapshot(store, 'one', JOB), 'tailor_resume': False}
    raw = sample(snapshot)
    raw.pop('sections')
    source = snapshot['resume_base']
    raw['contact'] = {
        'text': '(555)-123-4567 · jane@example.test',
        'citations': [
            {'source_id': source['source_id'], 'evidence_id': excerpt['evidence_id']}
            for excerpt in writing_evidence(source)
            if '(555)-123-4567' in excerpt['quote'] or 'jane@example.test' in excerpt['quote']
        ],
    }
    raw['summary'] = 'An overlong internal run summary. ' * 40
    draft, _, _ = validate_tailored_materials(raw, snapshot)
    assert len(draft.summary) <= 600
    raw['contact']['text'] = '(555)-123-4567 · wrong@example.test'
    with pytest.raises(ValueError, match='exactly as it appears'):
        validate_tailored_materials(raw, snapshot)


def test_text_only_draft_skips_rendering(tmp_path, monkeypatch):
    s=setup(tmp_path);rid=enqueue_writing(s,'one',JOB,structured=True)
    row=next(r for r in s.runs('one') if r['id']==rid)
    row['render_artifacts']=False
    raw=sample(row['snapshot'])
    monkeypatch.setattr('career_agent.writing_structured.render_documents', lambda *a, **kw: pytest.fail('Text-only run rendered a PDF'))
    class Model:
        def generate(self,messages,tools,system,**kwargs):
            name=tools[0]['name']
            value=raw if name=='submit_documents' else {'factual_pass':True,'ready_for_user_review':True,'assessment':{},'issues':[]}
            return ModelReply([{'type':'tool_use','id':name,'name':name,'input':value}])
    execute_writing(s,{'id':rid,'scope':'one','payload':row},Model())
    r=next(r for r in s.runs('one') if r['id']==rid)
    assert r['status']=='completed'
    assert r['writing_report']['artifacts'] is None


@pytest.mark.parametrize('invalid', [False, True])
def test_base_letter_edit_has_one_bounded_validation_repair_without_review(tmp_path, invalid):
    from career_agent.writing_store import save_material
    s=setup(tmp_path)
    save_material(s,'one','cover_letter_base','My letter','I led customer onboarding for 12 implementation projects.')
    rid=enqueue_writing(s,'one',JOB,tailor_resume=False)
    row=next(r for r in s.runs('one') if r['id']==rid)
    row['render_artifacts']=False
    raw=sample(row['snapshot']);raw.pop('sections');raw['resume_edits']=[]
    if invalid: raw['name']['text']='Wrong Name'
    class Model:
        calls=0
        def generate(self,messages,tools,system,**kwargs):
            self.calls+=1
            assert self.calls <= (2 if invalid else 1)
            if self.calls == 2: assert 'validation_feedback' in json.loads(messages[0]['content'])
            assert tools[0]['name']=='submit_documents'
            assert 'Keep its' in system
            return ModelReply([{'type':'tool_use','id':'draft','name':'submit_documents','input':raw}])
    model=Model();execute_writing(s,{'id':rid,'scope':'one','payload':row},model)
    result=next(r for r in s.runs('one') if r['id']==rid)
    assert model.calls==(2 if invalid else 1)
    assert result['status']==('partial' if invalid else 'completed')
    if not invalid:
        assert result['evaluation']['editorial_review']=='not_run'
        assert result['writing_report']['grounding']=='source_checks_only'
        assert result['writing_report']['no_resume_changes']


def test_letter_candidate_claim_cannot_use_employer_numbers(tmp_path):
    s=setup(tmp_path);snapshot=writing_snapshot(s,'one',JOB);raw=sample(snapshot)
    source={'source_id':'employer','source_kind':'job_description','text':'Led customer onboarding for 99 implementation projects.'}
    snapshot['sources']['employer']=source
    raw['cover_letter'][0]={'text':'I led customer onboarding for 99 implementation projects.','claim_type':'candidate','citations':[{'source_id':'employer','quote':source['text']}]}
    with pytest.raises(ValueError,match='resume evidence'): validate_documents(raw,snapshot)
    raw['cover_letter'][0]['citations']+=sample(snapshot)['cover_letter'][0]['citations']
    with pytest.raises(ValueError,match='numbers'): validate_documents(raw,snapshot)


def test_anchored_letter_edits_preserve_unchanged_text_and_resume(tmp_path):
    from career_agent.writing_store import save_material
    from career_agent.writing_documents import validate_tailored_materials
    from career_agent.writing_structured import letter_edit_volume
    s=setup(tmp_path)
    base='I led customer onboarding for 12 implementation projects.\n\nThank you for your consideration.'
    save_material(s,'one','cover_letter_base','My letter',base)
    snapshot=writing_snapshot(s,'one',JOB);snapshot['tailor_resume']=False
    raw=sample(snapshot);raw.pop('sections')
    citations=raw['cover_letter'][0]['citations']
    raw.update(cover_letter=[],cover_letter_citations=citations,cover_letter_edits=[{'before':'customer onboarding','after':'customer onboarding work','reason':'Small relevance edit','citations':citations}])
    draft,resume,_=validate_tailored_materials(raw,snapshot)
    letter='\n\n'.join(p.text for p in draft.cover_letter)
    assert letter==base.replace('customer onboarding','customer onboarding work')
    assert resume==snapshot['resume_base']['text']
    assert not letter_edit_volume(base,letter)['substantial_rewrite']
    assert letter_edit_volume(base,'Entirely different text')['substantial_rewrite']
    raw['cover_letter_edits'][0]['before']='nonexistent anchor'
    with pytest.raises(ValueError): validate_tailored_materials(raw,snapshot)


def test_cover_letter_overflow_cannot_be_delivered(tmp_path):
    from career_agent.writing_documents import Line
    s=setup(tmp_path);snapshot=writing_snapshot(s,'one',JOB);doc=validate_documents(sample(snapshot),snapshot)
    citation=doc.cover_letter[0].citations
    doc.cover_letter=[Line(text=('Long but ordinary wording for layout validation. '*25),citations=citation) for _ in range(5)]
    with pytest.raises(ValueError,match='layout overflow'):render_documents(tmp_path,'overflow',JOB,doc,{},snapshot)


def test_structured_memory_compaction_and_nonfatal_failure(tmp_path,monkeypatch):
    from career_agent.writing_structured import remember_writing
    from career_agent import consolidation
    store=setup(tmp_path)
    remember_writing(store,'one','writer-success',JOB['id'],'Draft ready','completed')
    assert store.get('one','memory_checkpoint','writing')
    def fail(*args,**kwargs): raise RuntimeError('Memory only failed')
    monkeypatch.setattr(consolidation,'record_run_memory',fail)
    remember_writing(store,'one','writer-failed-memory',JOB['id'],'Draft ready','completed')
    assert any(e['kind']=='memory_compaction_error' for e in store.events('one','writer-failed-memory'))


def test_fragmented_pdf_base_uses_paragraph_schema_without_mutating_source(tmp_path):
    from career_agent.writing_store import save_material
    s=setup(tmp_path)
    original='\n \n'.join(('Dear Team I led customer onboarding and implementation projects. '*10).split())
    save_material(s,'one','cover_letter_base','Uploaded letter',original)
    rid=enqueue_writing(s,'one',JOB,tailor_resume=False)
    row=next(r for r in s.runs('one') if r['id']==rid)
    class Model:
        def generate(self,messages,tools,system,**kwargs):
            context=json.loads(messages[0]['content'])
            assert context['readable_base_letter']==' '.join(original.split())
            assert 'cover_letter_edits' not in tools[0]['input_schema']['properties']
            raise ValueError('test boundary')
    execute_writing(s,{'id':rid,'scope':'one','payload':row},Model())
    assert row['snapshot']['cover_letter_base']['text']==original


def test_motivation_is_not_an_experience_claim_but_mixed_claim_still_is(tmp_path):
    from career_agent.writing_documents import Line, validate_line
    s=setup(tmp_path);snap=writing_snapshot(s,'one',JOB)
    source=next(v for v in snap['sources'].values() if v['source_kind']=='job_description')
    citation={'source_id':source['source_id'],'evidence_id':writing_evidence(source)[0]['evidence_id']}
    line=Line(text='I am applying because I want to help customers implement software.',claim_type='framing',citations=[citation])
    validate_line(line,snap,'any')
    line.text='I am applying because I led customer implementations.'
    with pytest.raises(ValueError,match='resume evidence'):validate_line(line,snap,'any')


def test_customer_experience_motivation_does_not_claim_candidate_experience(tmp_path):
    from career_agent.writing_documents import Line, validate_line
    s=setup(tmp_path); snap=writing_snapshot(s,'one',JOB)
    source=next(v for v in snap['sources'].values() if v['source_kind']=='job_description')
    citation={'source_id':source['source_id'],'evidence_id':writing_evidence(source)[0]['evidence_id']}
    line=Line(text='I want to support your focus on customer experience.',claim_type='framing',citations=[citation])
    validate_line(line,snap,'any')
    line.text='I want to join your team. Your blend of AI and human expertise interests me.'
    validate_line(line,snap,'any')
    line.text='I want to bring my experience in customer experience to your team.'
    with pytest.raises(ValueError,match='resume evidence'): validate_line(line,snap,'any')


def test_employer_name_digits_are_not_unsupported_metrics(tmp_path):
    from career_agent.writing_documents import Line, validate_line
    s=setup(tmp_path);snap=writing_snapshot(s,'one',{**JOB,'company':'11:11 Systems'})
    source=next(v for v in snap['sources'].values() if v['source_kind']=='job_description')
    citation={'source_id':source['source_id'],'evidence_id':writing_evidence(source)[0]['evidence_id']}
    line=Line(text='I want to join 11:11 Systems.',claim_type='framing',citations=[citation])
    validate_line(line,snap,'any')
    line.text='I want to join 11:11.'
    validate_line(line,snap,'any')
    line.text='I want to help 11:11 Systems reach 987654 customers.'
    with pytest.raises(ValueError,match='Unsupported numbers'):validate_line(line,snap,'any')


def test_cover_letter_settings_change_the_next_draft(tmp_path):
    store = setup(tmp_path)
    save_letter_settings(store, 'one', {'cover_letters': False, 'cover_letter_voice': 'Use short sentences.'})
    first = enqueue_writing(store, 'one', JOB, tailor_resume=False)
    row = store.get_run('one', first)
    execute_writing(store, {'id': first, 'scope': 'one', 'payload': row}, object())
    assert store.get_run('one', first)['writing_report']['cover_letter_text'] is None

    save_letter_settings(store, 'one', {'cover_letters': True, 'cover_letter_voice': 'Use short sentences.'})
    second = enqueue_writing(store, 'one', JOB, tailor_resume=False)
    assert second != first
    assert store.get_run('one', second)['snapshot']['cover_letter_voice'] == 'Use short sentences.'
    assert not writing_snapshot(store, 'one', JOB, include_cover_letter=False)['include_cover_letter']
