from career_agent.store import Store
from career_agent.writing_store import writing_snapshot, writing_inputs_changed, save_material


def test_versions_change_without_rewriting_prior_snapshot(tmp_path):
    s=Store(tmp_path);scope='one'
    s.put(scope,'document','doc',{'name':'resume.txt','text':'Led implementation projects and coordinated vendors.'})
    job={'id':'job','title':'Implementation Specialist','company':'Example','url':'https://example.com/job','description':'Coordinate customer rollouts and projects.'}
    s.put(scope,'job',job['id'],job)
    base=save_material(s,scope,'resume_variant','Base','Led implementation projects and coordinated vendors.')
    snap=writing_snapshot(s,scope,job);run={'snapshot':snap}
    assert not writing_inputs_changed(s,scope,run)
    s.put(scope,'job',job['id'],{**job,'assessed_at':'later','review_notes':['Check salary']})
    assert not writing_inputs_changed(s,scope,run)
    save_material(s,scope,'resume_variant','Base','Led software implementations and coordinated vendors.',material_id=base['id'],expected_version=1)
    assert writing_inputs_changed(s,scope,run)
    assert snap['resume_base']['text']=='Led implementation projects and coordinated vendors.'


def test_posting_and_new_upload_changes_mark_source_stale(tmp_path):
    s=Store(tmp_path);scope='one'
    s.put(scope,'document','doc',{'name':'resume.txt','text':'Led implementation projects and coordinated vendors.'})
    job={'id':'job','title':'Implementation Specialist','company':'Example','url':'https://example.com/job','description':'Coordinate customer rollouts and projects.'}
    s.put(scope,'job','job',job);run={'snapshot':writing_snapshot(s,scope,job)}
    assert not writing_inputs_changed(s,scope,run)
    s.put(scope,'job','job',{**job,'description':'Different role responsibilities.'})
    assert writing_inputs_changed(s,scope,run)
    s.put(scope,'job','job',job)
    s.put(scope,'document','new',{'name':'new.txt','text':'A newer resume upload with updated wording.'})
    assert writing_inputs_changed(s,scope,run)
