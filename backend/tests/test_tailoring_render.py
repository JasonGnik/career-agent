from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from pypdf import PdfReader

from career_agent.tailoring_render import render_cover, render_cover_pdf, render_resume


def line(section, text):
    return {'section': section, 'text': text, 'grounded': True}


def test_rendered_formats_preserve_reviewed_order_headings_and_digests():
    resume = {'lines': [
        line('Contact', 'Zoë Example'), line('Contact', 'zoe@example.test'),
        line('Summary', 'I design & build synthetic instruments.'),
        line('Experience', 'Analyst at Fictional Bell Co.'),
        line('Experience', 'Reduced latency by 40% for <10 channels.'),
        line('Skills', 'Python, C++'), line('Education', 'BS in Measurement'),
    ]}
    expected = ['Zoë Example', 'zoe@example.test', 'Summary', 'I design & build synthetic instruments.',
                'Experience', 'Analyst at Fictional Bell Co.', 'Reduced latency by 40% for <10 channels.',
                'Skills', 'Python, C++', 'Education', 'BS in Measurement']
    pdf = render_resume(resume)
    assert PdfReader(BytesIO(pdf)).pages[0].extract_text().splitlines() == expected
    assert render_resume(resume) == pdf
    docx = render_resume(resume, 'docx')
    with ZipFile(BytesIO(docx)) as archive:
        root = ElementTree.fromstring(archive.read('word/document.xml'))
        assert [p.find('.//{*}t').text for p in root.findall('.//{*}p')] == expected
        assert root.find('.//{*}tbl') is None
        assert not any('media/' in name for name in archive.namelist())
        for name in archive.namelist():
            assert archive.getinfo(name).date_time == (1980, 1, 1, 0, 0, 0)
    assert render_resume(resume, 'docx') == docx


def test_multiline_work_examples_flow_across_pages_in_order():
    bullets = [f'Example {i} documented the repeatable testing and calibration process for all devices '
               'in the instrument fixture laboratory.' for i in range(55)]
    pdf = render_resume({'lines': [line('Experience', text) for text in bullets]})
    pages = PdfReader(BytesIO(pdf)).pages
    assert len(pages) > 1
    assert ' '.join(' '.join(p.extract_text() for p in pages).split()) == ' '.join(['Experience', *bullets])


def test_cover_pdf_selectable_deterministic_and_grounded():
    paragraphs = ['I am interested in the opening.', 'I used Python to test 12 devices.',
                  'I would welcome a conversation about the team’s plans for Python.']
    cover = {'paragraphs': paragraphs, 'sentences': [
        {'text': t, 'grounded': True, 'paragraph_index': i} for i, t in enumerate(paragraphs)]}
    pdf = render_cover_pdf(cover)
    assert PdfReader(BytesIO(pdf)).pages[0].extract_text().splitlines() == paragraphs
    assert render_cover(cover) == pdf
    with ZipFile(BytesIO(render_cover(cover, 'docx'))) as archive:
        root = ElementTree.fromstring(archive.read('word/document.xml'))
        assert [p.find('.//{*}t').text for p in root.findall('.//{*}p')] == paragraphs
    cover['sentences'][1]['grounded'] = False
    with pytest.raises(ValueError, match='supported sentences'):
        render_cover(cover)
    cover['sentences'][1]['grounded'] = True
    cover['paragraphs'][1] = 'An unreviewed replacement.'
    with pytest.raises(ValueError, match='differ from'):
        render_cover(cover)


@pytest.mark.parametrize('format', ['pdf', 'docx'])
def test_empty_or_unverified_resume_cannot_be_attached(format):
    for lines in ([], [{'section': 'Experience', 'text': 'Invented work.', 'grounded': False}]):
        with pytest.raises(ValueError, match='grounded line|unsupported line'):
            render_resume({'lines': lines}, format)
