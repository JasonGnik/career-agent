from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from career_agent import letter_import
from career_agent.api import create_app
from career_agent.apply_deck import enqueue_prep, execute_deck
from career_agent.deck_offline import fixture_with_letter
from career_agent.providers import ModelReply
from test_apply_deck import SCOPE, store

PATH = '/apply-deck/cover-letters/import'
SOURCE = """Dear Canopy,

As a Designer at Elm, I led two launches. I want to be a Designer at Canopy.
Your investment in urban forests caught my attention.

Robin Example"""
FILE = {'file': ('letter.txt', SOURCE, 'text/plain')}


def upload(kind, source):
    buffer = BytesIO()
    if kind == 'pdf':
        pdf = Canvas(buffer, invariant=1)
        text = pdf.beginText(72, 720)
        for line in source.splitlines():
            text.textLine(line)
        pdf.drawText(text)
        pdf.save()
        mime = 'application/pdf'
    elif kind == 'docx':
        paragraphs = ''.join(f'<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>'
                             for line in source.split('\n'))
        with ZipFile(buffer, 'w') as docx:
            docx.writestr('word/document.xml',
                          '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                          f'<w:body>{paragraphs}</w:body></w:document>')
        mime = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    else:
        buffer.write(source.replace('\n', '\r\n').encode())
        mime = 'text/plain'
    return {'file': (f'letter.{kind}', buffer.getvalue(), mime)}


def provider(monkeypatch, swaps):
    calls = []

    class Fake:
        def generate(self, messages, tools, system, *, stage, output_limit):
            calls.append(stage)
            return ModelReply([dict(type='tool_use', name='mark_swaps', input=dict(swaps=swaps))], cost=.006)

    monkeypatch.setattr(letter_import, 'create_provider', lambda *args, **kwargs: Fake())
    return calls


def test_letter_proposal_requires_confirmation_then_renders_without_more_model_calls(store, monkeypatch):
    calls = provider(monkeypatch, [
        dict(quote='Canopy', occurrence=1, token='company'),
        dict(quote='Canopy', occurrence=2, token='company'),
        dict(quote='Designer', occurrence=2, token='role'),
        dict(quote='Your investment in urban forests caught my attention.', occurrence=1, token='why_team'),
        dict(quote='Robin Example', occurrence=1, token='name'),
    ])
    with TestClient(create_app(store.app_path.parent)) as client:
        original = client.get('/profile/intake').json()['cover_template']
        enqueue_prep(store, SCOPE, 1)
        prepared = execute_deck(store, store.claim(), reader=fixture_with_letter)
        before = client.get('/apply-deck/1/detail').json()
        result = client.post(PATH + '?detect=true', files=FILE)
        assert result.headers['cache-control'] == 'no-store'
        template = result.json()['template']
        assert template == ('Dear {company},\n\nAs a Designer at Elm, I led two launches. '
                            'I want to be a {role} at {company}.\n{why_team}\n\n{name}')
        assert result.json()['cost_usd'] == .006
        assert client.get('/profile/intake').json()['cover_template'] == original
        template = template.replace('Dear', 'Hello')
        client.post('/apply-deck/intake', json=dict(id='template', value=template)).raise_for_status()
        assert client.get('/profile/intake').json()['cover_template'] == template
        card = client.get('/apply-deck/1/detail').json()
        assert card['version'] == before['version'] == prepared['version']
        assert card['review_snapshot'] != before['review_snapshot']
        assert card['letter'].startswith('Hello Example Studio,\n\nAs a Designer at Elm')
        assert f"I want to be a {card['job']['title']} at Example Studio." in card['letter']
        assert 'Example Studio’s priorities' in card['letter']
        assert client.get('/apply-deck/1/manual-materials').json()['letter'] == card['letter']
        assert calls == ['interview']


def test_wrapped_model_quotes_replace_only_the_matching_source_span(store, monkeypatch):
    source = 'Dear Elm,\n\nI am applying for the Audio Systems\nDesigner role at Elm.\n\nRory Fiction'
    provider(monkeypatch, [
        dict(quote='Elm', occurrence=2, token='company'),
        dict(quote='Audio Systems Designer', occurrence=1, token='role'),
    ])
    with TestClient(create_app(store.app_path.parent)) as client:
        result = client.post(PATH + '?detect=true', files={'file': ('letter.txt', source, 'text/plain')}).json()
        assert result['source'] == source
        assert result['template'] == 'Dear Elm,\n\nI am applying for the {role} role at {company}.\n\nRory Fiction'


def test_import_keeps_larger_swap_when_the_model_also_marks_its_components(store, monkeypatch):
    source = 'Dear Elm Industries,\n\nElm makes transit maps. I am applying for the Map Designer role at Elm.'
    provider(monkeypatch, [
        dict(quote='Elm Industries', occurrence=1, token='company'),
        dict(quote='Elm', occurrence=1, token='company'),
        dict(quote='Elm', occurrence=2, token='company'),
        dict(quote='Elm makes transit maps.', occurrence=1, token='why_team'),
        dict(quote='Map Designer', occurrence=1, token='role'),
        dict(quote='Designer', occurrence=1, token='role'),
        dict(quote='Elm', occurrence=3, token='company'),
    ])
    with TestClient(create_app(store.app_path.parent)) as client:
        result = client.post(PATH + '?detect=true', files={'file': ('letter.txt', source, 'text/plain')}).json()
    assert result == dict(source=source, template='Dear {company},\n\n{why_team} '
                         'I am applying for the {role} role at {company}.', cost_usd=.006)


@pytest.mark.parametrize('kind, source, swaps, expected', [
    (
        'pdf',
        'Dear Fenwick Relay,\n \nAs a Signal Designer at Mica Vale, I tested four prototypes.\n'
        'I am applying for the Signal Designer role at Fenwick Relay.\n'
        'Your coastal monitoring team makes tide data\navailable to rural harbor operators.\n'
        ' \nRegards,\nRory Fiction',
        [
            ('Fenwick Relay', 1, 'company'),
            ('Signal Designer', 2, 'role'),
            ('Fenwick Relay', 2, 'company'),
            ('Your coastal monitoring team makes tide data\navailable to rural harbor operators.', 1, 'why_team'),
            ('Rory Fiction', 1, 'name'),
        ],
        'Dear {company},\n \nAs a Signal Designer at Mica Vale, I tested four prototypes.\n'
        'I am applying for the {role} role at {company}.\n{why_team}\n \nRegards,\n{name}',
    ),
    (
        'docx',
        '\nMarlowe Example | marlowe@example.invalid\n\nHiring panel, Quartz Fleet\n\n'
        'I am applying to Quartz Fleet for the Transit Analyst position.\n'
        'At Reed Yard I built two schedules. Your depot team publishes clear service maps!\n'
        '\nSincerely,\nMarlowe Example\n',
        [
            ('Quartz Fleet', 1, 'company'),
            ('Quartz Fleet', 2, 'company'),
            ('Transit Analyst', 1, 'role'),
            ('Your depot team publishes clear service maps!', 1, 'why_team'),
            ('Marlowe Example', 2, 'name'),
        ],
        '\nMarlowe Example | marlowe@example.invalid\n\nHiring panel, {company}\n\n'
        'I am applying to {company} for the {role} position.\n'
        'At Reed Yard I built two schedules. {why_team}\n\nSincerely,\n{name}\n',
    ),
    (
        'txt',
        '\n  Hello hiring team,\n\n\tI am applying for the Museum Cartographer role.\n'
        '\tAt Birch Loom, I labeled 27 maps.\n\nThanks,\nCasey Fiction  \n\n',
        [
            ('Museum Cartographer', 1, 'role'),
            ('Casey Fiction', 1, 'name'),
        ],
        '\n  Hello hiring team,\n\n\tI am applying for the {role} role.\n'
        '\tAt Birch Loom, I labeled 27 maps.\n\nThanks,\n{name}  \n\n',
    ),
])
def test_imported_letter_preserves_unmarked_text_for_later_jobs(store, monkeypatch, kind, source, swaps, expected):
    calls = provider(monkeypatch, [dict(quote=quote, occurrence=occurrence, token=token)
                                   for quote, occurrence, token in swaps])
    with store.db() as db:
        db.execute("""INSERT INTO finder_jobs(scope,run_id,canonical_url,company_key,route,posting,created_at,status)
            SELECT scope,run_id,canonical_url||'2','second',route,json_set(posting,'$.company','Example Archive',
                '$.title','Curator','$.url',canonical_url||'2'),created_at,'saved' FROM finder_jobs WHERE id=1""")
    with TestClient(create_app(store.app_path.parent)) as client:
        imported = client.post(PATH + '?detect=true', files=upload(kind, source)).json()
        assert imported == dict(source=source, template=expected, cost_usd=.006)
        client.post('/apply-deck/intake', json=dict(id='template', value=imported['template'])).raise_for_status()
        assert client.get('/profile/intake').json()['cover_template'] == expected
        for job_id, company, role in [(1, 'Example Studio', 'Engineer'), (2, 'Example Archive', 'Curator')]:
            enqueue_prep(store, SCOPE, job_id)
            card = execute_deck(store, store.claim(), reader=fixture_with_letter)
            rendered = expected.format(company=company, role=role, name='Example',
                                       why_team=f'I’d welcome a conversation about {company}’s priorities '
                                                'for the team and where my experience could help.')
            assert card['letter'] == rendered
            assert client.get(f'/apply-deck/{job_id}/manual-materials').json()['letter'] == rendered
    assert calls == ['interview']


@pytest.mark.parametrize('bad', [
    dict(quote='Invented text', occurrence=1, token='company'),
    dict(quote='Canopy', occurrence=3, token='company'),
    dict(quote='Dear Canopy', occurrence=1, token='why_team'),
    dict(quote='Canopy', occurrence=1, token='unknown'),
])
def test_invalid_swaps_preserve_original_without_retry(store, monkeypatch, bad):
    calls = provider(monkeypatch, [dict(quote='Canopy', occurrence=1, token='company'), bad])
    with TestClient(create_app(store.app_path.parent)) as client:
        response = client.post(PATH + '?detect=true', files=FILE).json()
        assert response['warning']
        assert response['template'] == SOURCE
        assert calls == ['interview']


def test_letter_manual_mode_and_invalid_uploads_skip_ai(store, monkeypatch):
    calls = provider(monkeypatch, [])
    with TestClient(create_app(store.app_path.parent)) as client:
        assert client.post(PATH, files=FILE).json()['template'] == SOURCE
        for file in [('letter.pdf', 'not a pdf'), ('letter.txt', 'a' * 12001), ('letter.exe', SOURCE)]:
            assert client.post(PATH + '?detect=true', files={'file': file}).status_code == 422
        assert not calls
