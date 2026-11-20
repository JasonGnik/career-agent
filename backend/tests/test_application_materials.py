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


def test_tailored_resume_only_pdf_renders_validated_text_and_checks_digest(tmp_path):
    from pypdf import PdfReader
    from career_agent.application_materials import writing_attachments
    from career_agent.writing_documents import TailoredMaterials, render_documents
    job = {'id':'job','title':'Analyst','company':'Example'}
    text = 'Test Candidate\nDocumented rollout steps and trained operators.'
    manifest = render_documents(tmp_path, 'writer', job, TailoredMaterials(summary='Resume wording updated.'),
        {}, {'resume_base':{'source_id':'document:doc'}}, tailored_resume_text=text)
    run = {'status':'completed','agent':'writing','job':job,
           'writing_report':{'artifacts':manifest,'resume_text':text,'no_resume_changes':False}}
    store = SimpleNamespace(app_path=tmp_path/'app.db',get_run=lambda *args:run)
    artifacts = writing_attachments(store,'scope','job','writer','doc')
    assert list(artifacts) == ['resume']
    path = artifacts['resume']['path']
    assert text in PdfReader(path).pages[0].extract_text()
    from pathlib import Path
    Path(path).write_bytes(b'%PDF-changed')
    with pytest.raises(ValueError,match='integrity'):
        writing_attachments(store,'scope','job','writer','doc')
