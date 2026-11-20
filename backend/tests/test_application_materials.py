import hashlib
from types import SimpleNamespace
import pytest
from career_agent.application_materials import cover_letter_artifact


def test_letter_is_bound_to_job_resume_and_immutable_pdf(tmp_path):
    root=tmp_path/'materials';root.mkdir()
    path=root/'cover-letter.pdf';path.write_bytes(b'%PDF-test')
    run={'id':'writer','status':'completed','agent':'writing','job':{'id':'job'},'writing_report':{'no_resume_changes':True,'artifacts':{'job_id':'job','source_resume':'document:resume','documents':{'cover_letter':{'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}}}}}
    store=SimpleNamespace(app_path=tmp_path/'application.db',get_run=lambda scope,id: run if id==run['id'] else None)
    assert cover_letter_artifact(store,'scope','job','writer','resume')['path']==str(path)
    with pytest.raises(ValueError):cover_letter_artifact(store,'scope','other-job','writer','resume')
    with pytest.raises(ValueError):cover_letter_artifact(store,'scope','job','writer','other-resume')
    path.write_bytes(b'%PDF-changed')
    with pytest.raises(ValueError):cover_letter_artifact(store,'scope','job','writer','resume')
