from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.cover_letter import build_cover_letter
from career_agent.letter_policy import LetterChoice, get_policy, save_choice
from career_agent.writing import execute_writing
from career_agent.writing_store import enqueue_writing
from test_writing import JOB, setup

URL = '/apply-deck/letter-policy'


def original_pdf():
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(400, 650)
    writer.add_metadata({'/Title': '{company} {role} {name}'})
    writer.write(output)
    return output.getvalue()


def test_blank_and_original_pdf(tmp_path):
    client = TestClient(create_app(tmp_path))
    assert client.get(URL).json()['mode'] == 'legacy'
    assert client.put(URL, json={'mode': 'pdf'}).status_code == 422
    assert client.put(URL, json={'mode': 'blank'}).json()['optional'] is False
    blank = client.get(URL + '/pdf').content
    page, = PdfReader(BytesIO(blank)).pages
    assert not page.extract_text() and not page.get_contents()
    data = original_pdf()
    assert client.post('/documents?kind=cover_letter&optional=true', files={'file': ('letter.pdf', data)}).is_success
    client = TestClient(create_app(tmp_path))
    assert client.get(URL).json() == dict(mode='pdf', optional=True, has_pdf=True, text='')
    assert client.post('/documents?kind=cover_letter', files={'file': ('bad.pdf', b'bad')}).status_code == 422
    assert client.get(URL + '/pdf').content == data
    assert client.put(URL, json={'mode': 'blank'}).is_success
    assert client.get(URL + '/pdf').content == blank
    assert client.put(URL, json={'mode': 'none'}).is_success
    assert client.get(URL + '/pdf').status_code == 409
    assert client.put(URL, json={'mode': 'pdf'}).is_success
    assert client.get(URL + '/pdf').content == data
    assert not client.app.state.store.all(LOCAL_SCOPE, 'writing_material')


@pytest.mark.parametrize('mode', ['none', 'blank', 'pdf', 'text'])
def test_no_letter_calls_even_for_queued_writing(tmp_path, monkeypatch, mode):
    store = setup(tmp_path)
    def forbidden(*args, **kwargs):
        pytest.fail('Unexpected AI request')
    monkeypatch.setattr('career_agent.writing.create_provider', forbidden)
    monkeypatch.setattr('career_agent.writing_structured.create_provider', forbidden)
    old = enqueue_writing(store, 'one', JOB, tailor_resume=False)
    save_choice(store, 'one', LetterChoice(mode=mode, text='{name} at {company} for {role}'),
                pdf=original_pdf() if mode == 'pdf' else None)
    policy = get_policy(store, 'one')
    if mode == 'text':
        assert policy.render(JOB) == '{name} at ' + JOB['company'] + ' for ' + JOB['title']
    build_cover_letter(store, 'one', JOB, {}, call=forbidden)
    new = enqueue_writing(store, 'one', JOB, tailor_resume=False)
    for rid in (old, new):
        execute_writing(store, {'scope': 'one', 'id': rid, 'payload': store.get_run('one', rid)})
    assert store.get_run('one', new)['status'] == 'completed'
    assert store.get_run('one', new)['writing_report']['cover_letter_text'] is None


def test_automatic_import_is_unavailable_with_an_explicit_choice(tmp_path):
    client = TestClient(create_app(tmp_path))
    client.put(URL, json={'mode': 'blank'})
    result = client.post('/apply-deck/cover-letters/import?detect=true',
                         files={'file': ('test.txt', b'This should never reach the swap detector.')})
    assert result.status_code == 409
