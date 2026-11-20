from career_agent.harness_contracts import contract, record_contract
from career_agent.store import Store


def test_role_models_and_scaled_discovery(monkeypatch):
    monkeypatch.setattr('career_agent.harness_contracts.settings',lambda:{'CAREER_OPPORTUNITY_MODEL':'search-model','CAREER_WRITING_MODEL':'writer-model','CAREER_APPLICATION_MODEL':'browser-model','CAREER_JUDGMENT_MODEL':'judge-model'})
    assert contract('writing')['model']=='writer-model'
    assert contract('writing')['tools']==['submit_documents']
    assert contract('writing')['limits']['model_calls']==2
    assert contract('writing')['prompt_path'].endswith('base-letter-system.md')
    assert contract('applying')['judgment_model']=='judge-model'
    assert contract('opportunity',max_results=20)['limits']['model_turns']==20
    assert contract('applying',max_turns=24)['limits']['model_turns']==24


def test_run_snapshot_does_not_change_when_defaults_change(tmp_path,monkeypatch):
    monkeypatch.setattr('career_agent.harness_contracts.settings',lambda:{'CAREER_OPPORTUNITY_MODEL':'default'})
    store=Store(tmp_path)
    record_contract(store,'u','run','writing',model='actual-model')
    monkeypatch.setattr('career_agent.harness_contracts.settings',lambda:{'CAREER_OPPORTUNITY_MODEL':'new-model'})
    snapshot=store.events('u','run')[0]['payload']
    assert snapshot['model']=='actual-model'
    assert snapshot['configuration_kind']=='run_snapshot'
    assert snapshot['prompt_sha256']
