from types import SimpleNamespace
from career_agent.application_judgment import assess_questions

class Store:
    def __init__(self): self.events=[]
    def all(self,*args): return []
    def get(self,*args): return {}
    def event(self,*args): self.events.append(args[-2:])

class Provider:
    def __init__(self,answer): self.answer=answer
    def generate(self,*args,**kw):
        return SimpleNamespace(call_id='test',blocks=[{'type':'tool_use','name':'assess_answers','input':{'answers':[self.answer]}}])

def test_supported_answer_requires_actual_citation_and_stays_a_judgment():
    q='Have you written configuration documentation?'
    a={'question':q,'status':'supported','answer':'Yes','explanation':'Explicit documentation work','plain_question':'Did you write setup instructions?',
       'evidence':[{'source_id':'resume:doc:0','quote':'Wrote configuration documentation.'}]}
    s=Store();doc={'id':'doc','text':'Wrote configuration documentation.'}
    result=assess_questions(s,'scope','run',Provider(a),doc,[q])[0]
    assert result['status']=='supported' and result['source_type']=='model_judgment'
    a['evidence'][0]['quote']='Built integrations'
    assert assess_questions(s,'scope','run',Provider(a),doc,[q])[0]['status']=='ask_user'

def test_missing_evidence_and_sensitive_inference_require_user():
    q='Do you require visa sponsorship?'
    a={'question':q,'status':'supported','answer':'No','evidence':[{'source_id':'resume:d:0','quote':'Lives in Chicago'}]}
    assert assess_questions(Store(),'s','r',Provider(a),{'id':'d','text':'Lives in Chicago'},[q])[0]['status']=='ask_user'
    a['question']='Have you built APIs?';a['evidence']=[]
    assert assess_questions(Store(),'s','r',Provider(a),{'id':'d','text':''},[a['question']])[0]['status']=='ask_user'


def test_plain_authorization_question_does_not_confuse_visa_and_permission():
    from career_agent.application_judgment import plain_question
    assert plain_question('Are you legally authorized to work in the United States?', 'without needing a visa')=='Are you currently allowed to work in the United States?'


def test_confirmed_auth_paraphrases_do_not_require_reconfirmation():
    from career_agent.application_judgment import confirmed_equivalent
    p={'answers':{'Are you legally authorized to work in the United States?':'Yes'}}
    assert confirmed_equivalent(p,'Are you legally eligible for employment in the United States? *')[1]=='Yes'
    assert confirmed_equivalent(p,'Are you legally eligible for employment in Canada?') is None


def test_malformed_judgment_is_technical_failure_not_missing_fact():
    import pytest
    with pytest.raises(ValueError,match='incomplete'):
        assess_questions(Store(),'s','r',Provider({}),{'id':'d','text':''},['Question?'])


def test_pdf_quote_layout_normalization_does_not_change_facts():
    from career_agent.application_judgment import quote_matches
    assert quote_matches('Project Manager Sep. 2024 – Apr. 2026','Project\n Manager S\n ep. 2024 - Apr. 2026')
    assert not quote_matches('Project Manager 2019 - 2026','Project Manager 2024 - 2026')


def test_supported_judgment_cache_invalidates_when_resume_changes():
    class CachedStore(Store):
        def __init__(self): super().__init__();self.records={}
        def get(self,scope,kind,key): return self.records.get((kind,key),{})
        def put(self,scope,kind,key,value): self.records[kind,key]=value
    class CountProvider(Provider):
        def __init__(self,a): super().__init__(a);self.calls=0
        def generate(self,*a,**kw): self.calls+=1;return super().generate(*a,**kw)
    q='Built a product?';doc={'id':'d','text':'Built a product.'}
    provider=CountProvider({'question':q,'status':'supported','answer':'Yes','evidence':[{'source_id':'resume:d:0','quote':'Built a product.'}]})
    store=CachedStore()
    assess_questions(store,'s','r1',provider,doc,[q]);assess_questions(store,'s','r2',provider,doc,[q])
    assert provider.calls==1
    assess_questions(store,'s','r3',provider,dict(doc,text=doc['text']+' More facts.'),[q])
    assert provider.calls==2


def test_general_work_country_requires_us_job_context():
    from career_agent.application_judgment import confirmed_equivalent
    p={'answers':{'Are you legally authorized to work in the United States?':'Yes'}}
    q='Are you legally authorized to work in one of the countries where this role is based? *'
    assert confirmed_equivalent(p,q,{'location':'United States'})[1]=='Yes'
    assert confirmed_equivalent(p,q,{'location':'Canada'}) is None


def test_salary_judgment_needs_explicit_user_delegation():
    class PolicyStore(Store):
        def get(self,scope,kind,key):
            return {'judgment_policy':{'salary_discretion':True}} if kind=='application_profile' else {}
    q='What is your salary expectation?'
    a={'question':q,'status':'supported','answer':'USD 90,000–100,000','evidence':[{'source_id':'employer:posting','quote':'90000'}]}
    args=('s','r',Provider(a),{'id':'d','text':'Implementation professional'},[q])
    assert assess_questions(PolicyStore(),*args,job_context={'salary_min':90000})[0]['status']=='supported'
    assert assess_questions(Store(),*args,job_context={'salary_min':90000})[0]['status']=='ask_user'


def test_employer_and_draft_quotes_cannot_prove_candidate_experience():
    q='Have you built APIs?'
    for source in ('employer:posting','draft:cover_letter'):
        a={'question':q,'status':'supported','answer':'Yes','evidence':[{'source_id':source,'quote':'Built APIs'}]}
        result=assess_questions(Store(),'s','r',Provider(a),{'id':'d','text':'Customer service'},[q],job_context={'posting_text':'Built APIs'},cover_letter='Built APIs')[0]
        assert result['status']=='ask_user'


def test_sensitive_paraphrases_never_inferred_from_resume():
    for q in ('Are you legally authorized to work here?', 'Are you eligible for employment?', 'What is your race?', 'Are you willing to relocate?', 'Do you agree to a background check?'):
        a={'question':q,'status':'supported','answer':'Yes','evidence':[{'source_id':'resume:d:0','quote':'Worked in Chicago'}]}
        assert assess_questions(Store(),'s','r',Provider(a),{'id':'d','text':'Worked in Chicago'},[q])[0]['status']=='ask_user'


def test_partial_cache_only_assesses_missing_questions_and_model_invalidates():
    class Cache(Store):
        def __init__(self): super().__init__();self.records={}
        def get(self,scope,kind,key): return self.records.get((kind,key),{})
        def put(self,scope,kind,key,value): self.records[kind,key]=value
    class Count(Provider):
        model='one'
        def generate(self,messages,*a,**kw):
            import json
            self.seen=json.loads(messages[0]['content'])['questions']
            return super().generate(messages,*a,**kw)
    doc={'id':'d','text':'Built APIs'};q='Built APIs?';q2='Built software?'
    provider=Count({'question':q,'status':'supported','answer':'Yes','evidence':[{'source_id':'resume:d:0','quote':'Built APIs'}]});store=Cache()
    assess_questions(store,'s','r',provider,doc,[q],question_options={q:['Yes','No']})
    provider.answer={**provider.answer,'question':q2}
    results=assess_questions(store,'s','r',provider,doc,[q,q2],question_options={q:['Yes','No'],q2:['Yes','No']})
    assert provider.seen==[q2] and len(results)==2
    provider.model='two';provider.answer={**provider.answer,'question':q}
    assess_questions(store,'s','r',provider,doc,[q],question_options={q:['Yes','No']})
    assert provider.seen==[q]


def test_mixed_employer_citation_does_not_launder_qualification():
    q='Have you built APIs?'
    a={'question':q,'status':'supported','answer':'Yes','evidence':[{'source_id':'resume:d:0','quote':'Customer service'}, {'source_id':'employer:posting','quote':'Built APIs'}]}
    result=assess_questions(Store(),'s','r',Provider(a),{'id':'d','text':'Customer service'},[q],job_context={'posting_text':'Built APIs'})[0]
    assert result['status']=='ask_user'


def test_identical_employer_question_isolated_per_job_and_cache():
    import json
    from career_agent.application_judgment import answers_for_job,evidence_for
    q='What interests you about this company?'
    class Scoped(Store):
        def __init__(self):
            super().__init__();self.records={('application_profile','current'):{'answers':{'Shared fact?':'Yes'}},
                ('job_answers','one'):{'answers':{q:'Company one product'}},
                ('job_answers','two'):{'answers':{q:'Company two customers'}}}
        def get(self,scope,kind,key):return self.records.get((kind,key),{})
        def put(self,scope,kind,key,value):self.records[kind,key]=value
    class ScopedProvider:
        model='same-model'
        calls=0
        def generate(self,messages,*args,**kwargs):
            self.calls+=1;data=json.loads(messages[0]['content'])
            source=next(x for x in data['sources'] if q in x['text'])
            answer=source['text'].split('User-confirmed answer: ')[1]
            return SimpleNamespace(call_id=str(self.calls),blocks=[{'type':'tool_use','name':'assess_answers','input':{'answers':[{'question':q,'status':'supported','answer':answer,'evidence':[{'source_id':source['id'],'quote':source['text']}]}]}}])
    store=Scoped();provider=ScopedProvider();doc={'id':'d','text':'Resume'}
    assert answers_for_job(store,'s','one')[q]=='Company one product'
    assert answers_for_job(store,'s','two')[q]=='Company two customers'
    assert q not in answers_for_job(store,'s')
    first=assess_questions(store,'s','r',provider,doc,[q],job_id='one')[0]
    second=assess_questions(store,'s','r',provider,doc,[q],job_id='two')[0]
    assert first['answer']=='Company one product' and second['answer']=='Company two customers'
    assess_questions(store,'s','r',provider,doc,[q],job_id='one')
    assert provider.calls==2
    # Even identical context/answers must retain the destination's cache boundary.
    store.records['job_answers','two']['answers'][q]='Company one product'
    assess_questions(store,'s','r',provider,doc,[q],job_id='two')
    assert provider.calls==3


def test_motivation_mixed_evidence_needs_delegation_and_never_draft_facts():
    class Policy(Store):
        def get(self,scope,kind,key):
            return {'judgment_policy':{'motivation_drafting':True}} if kind=='application_profile' else {}
    q='Why do you want to join this company?'
    a={'question':q,'status':'supported','answer':'My onboarding work fits your customer focus.','evidence':[{'source_id':'resume:d:0','quote':'Led onboarding'}, {'source_id':'employer:posting','quote':'Customer focus'}]}
    args=('s','r',Provider(a),{'id':'d','text':'Led onboarding'},[q])
    assert assess_questions(Policy(),*args,job_context={'posting_text':'Customer focus'})[0]['status']=='supported'
    assert assess_questions(Store(),*args,job_context={'posting_text':'Customer focus'})[0]['status']=='ask_user'
    a['evidence'].append({'source_id':'draft:cover_letter','quote':'Invented experience'})
    assert assess_questions(Policy(),*args,job_context={'posting_text':'Customer focus'},cover_letter='Invented experience')[0]['status']=='ask_user'


def test_motion_motivation_question_is_drafting_not_qualification():
    from career_agent.application_judgment import question_category
    assert question_category('What made you want this role at Motion specifically? *')=='motivation'


def test_goodship_visa_examples_reuse_confirmed_sponsorship_answer():
    from career_agent.application_judgment import confirmed_equivalent
    source='Will you now, or in the future, require sponsorship for employment visa status (e.g. H-1B visa status)?'
    target='Will you now or in the future require sponsorship for employment visa status, such as H-1B, TN, E-3, O-1, or other work authorization?*'
    assert confirmed_equivalent({'answers':{source:'No'}},target)==(source,'No')


def test_confirmed_sponsorship_ignores_example_punctuation_not_scope():
    from career_agent.application_judgment import confirmed_equivalent
    saved='Will you now or in the future require visa sponsorship to work in the United States?'
    profile={'answers':{saved:'No'}}
    question='Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status)'
    assert confirmed_equivalent(profile,question)==(saved,'No')
    assert confirmed_equivalent(profile,'Will you require visa sponsorship to work in Canada?') is None
    assert confirmed_equivalent(profile,'Will you NOT require sponsorship for employment visa status?') is None


def test_compound_eligibility_requires_both_confirmed_facts_and_profile_link():
    from career_agent.application_judgment import confirmed_equivalent
    profile={'linkedin_url':'https://www.linkedin.com/in/example','answers':{
      'Are you legally authorized to work in the United States?':'Yes',
      'Will you now or in the future require visa sponsorship to work in the United States?':'No'}}
    assert confirmed_equivalent(profile,'Are you eligible to work in the U.S. without sponsorship?')[1]=='Yes'
    assert confirmed_equivalent(profile,'Please provide a link to your LinkedIn profile')[1]==profile['linkedin_url']
    profile['answers'].pop('Will you now or in the future require visa sponsorship to work in the United States?')
    assert confirmed_equivalent(profile,'Are you eligible to work in the U.S. without sponsorship?') is None


def test_retrieve_prior_experience_answer_without_importing_job_consent():
    from career_agent.application_judgment import evidence_for
    class PriorStore(Store):
        def all(self,scope,kind):
            if kind=='job_answers':return [{'id':'prior','origin':'user_confirmation','answers':{
                'How many years of experience at a SaaS company?':'2',
                'Are you willing to travel for this SaaS company?':'Yes'}}]
            return []
    evidence=evidence_for(PriorStore(),'s',{'id':'d','text':'Resume'},['Do you have SaaS experience?'],'current')
    assert any('User-confirmed answer: 2' in x['text'] for x in evidence)
    assert not any('travel' in x['text'] for x in evidence)


def test_salary_discretion_cannot_undercut_saved_minimum():
    import pytest
    class SalaryStore(Store):
        def get(self,scope,kind,key):
            return {'judgment_policy':{'salary_discretion':True}} if kind=='application_profile' else {}
        def discovery_snapshot(self,scope):
            return {'preferences':{'salary_min':90000,'salary_currency':'USD'}}
    q='What are your compensation expectations?'
    a={'question':q,'status':'supported','answer':'$75,000 - $90,000 per year',
       'evidence':[{'source_id':'candidate:compensation_preferences','quote':'Saved minimum annual salary: 90000 USD.'}]}
    with pytest.raises(ValueError,match='saved minimum'):
        assess_questions(SalaryStore(),'s','r',Provider(a),{'id':'d','text':'Resume'},[q])
    a['answer']='USD 90k–100k per year'
    assert assess_questions(SalaryStore(),'s','r',Provider(a),{'id':'d','text':'Resume'},[q])[0]['status']=='supported'


def test_choice_contract_rejects_multiple_choices_and_contradictory_answer():
    from career_agent.application_judgment import answer_contract_errors
    q='Experience?'
    assert answer_contract_errors([{'question':q,'status':'supported','answer':'Epic; APIs'}],[q],{q:['Epic','APIs']})
    assert answer_contract_errors([{'question':q,'status':'supported','answer':'Yes','explanation':'Only 2 years; Answer is No.'}],[q],{q:['Yes','No']})
    assert not answer_contract_errors([{'question':q,'status':'supported','answer':'No','explanation':'Only 2 years; Answer is No.'}],[q],{q:['Yes','No']})


def test_invalid_answer_has_only_one_corrective_retry():
    import pytest
    q='Experience?'
    class Invalid(Provider):
        def __init__(self): self.calls=0
        def generate(self,*args,**kwargs):
            self.calls+=1
            return Provider({'question':q,'status':'supported','answer':'Yes','explanation':'Answer is No.'}).generate()
    provider=Invalid(); store=Store()
    with pytest.raises(ValueError,match='one corrective retry'):
        assess_questions(store,'s','r',provider,{'id':'d','text':''},[q],question_options={q:['Yes','No']})
    assert provider.calls==2
    assert len([e for e in store.events if e[0]=='answer_judgment_validation_failed'])==2


def test_employment_visa_sponsorship_paraphrase_uses_confirmed_answer():
    from career_agent.application_judgment import confirmed_equivalent
    p={'answers':{'Will you now, or in the future, require sponsorship for employment visa status (e.g. H-1B visa status)?':'No'}}
    assert confirmed_equivalent(p,'Do you now, or will you in the future, require sponsorship for employment visa status?')[1]=='No'


def test_employment_history_date_is_not_future_availability():
    from career_agent.application_judgment import question_category
    assert question_category('Employment history: Start date month*')=='qualification'
    assert question_category('Earliest start date*')=='preference'


def test_uploaded_base_letter_is_evidence_but_generated_letter_is_not():
    from career_agent.application_judgment import evidence_for, confirmed_equivalent
    class Materials(Store):
        def all(self,scope,kind):
            return [{'id':'user','kind':'cover_letter_base','origin':'user','text':'I use AI for coding every day.'},{'id':'generated','kind':'cover_letter_base','origin':'model','text':'Invented.'}] if kind=='writing_material' else []
    sources=evidence_for(Materials(),'s',{'id':'d','text':'Resume'},['How do you use AI?'])
    assert any(x['id'].startswith('user_letter:user:') for x in sources)
    assert not any('Invented.' in x['text'] for x in sources)
    assert confirmed_equivalent({},'How did you hear about us?',{'url':'https://www.linkedin.com/jobs/view/123/'})[1]=='LinkedIn'


def test_model_citation_cannot_establish_eligibility_from_an_unrelated_fact():
    doc = {'id': 'd', 'text': 'Built a reporting tool.'}
    for label, choices in [('Which status?', ['Top Secret', 'Secret']), ('Do you have a licence?', ['Yes', 'No'])]:
        proposal = {'question': label, 'status': 'supported', 'answer': choices[0],
                    'evidence': [{'source_id': 'resume:d:0', 'quote': doc['text']}]}
        result, = assess_questions(Store(), 's', 'r', Provider(proposal), doc, [label],
                                   question_options={label: choices})
        assert result['status'] == 'ask_user' and not result['answer']
