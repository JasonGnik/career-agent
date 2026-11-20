"""Score literal field/value predictions, then verify provenance on every prediction."""
import io
import json
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from career_agent.profile_import import parse_document


FIXTURES = Path(__file__).parent / 'fixtures' / 'profile'
DOCUMENTS = ['resume.pdf', 'resume.docx', 'resume.txt', 'linkedin.pdf']


@pytest.mark.parametrize('name', DOCUMENTS)
def test_import_precision_recall(name):
    path = FIXTURES / name
    kind = 'linkedin' if name == 'linkedin.pdf' else 'resume'
    reference = json.loads((FIXTURES / (name + '.expected.json')).read_text())
    expected = set(reference.items())
    source, facts = parse_document(path.read_bytes(), name, kind, source_ref='document-123')
    observed = {(f['key'], f['value']) for f in facts}
    for fact in facts:
        assert fact['source_kind'] == kind and fact['source_ref'] == 'document-123'
        assert fact['quote'] and fact['quote'] in source
        assert 0 <= fact['confidence'] <= 1
        assert fact['category'] == fact['key'].split('.')[0]
    correct = len(expected & observed)
    precision, recall = correct / len(observed), correct / len(expected)
    print(f'{name}: {correct}/{len(expected)} fields, precision={precision:.1%}, recall={recall:.1%}')
    assert precision == recall == 1, (expected - observed, observed - expected)


def test_precision_recall_by_field():
    def family(key):
        category, *path = key.split('.')
        if category in ('experience', 'education'):
            return category + '.' + path[1]
        if category in ('identity', 'profile'):
            return key
        return category

    expected, observed = set(), set()
    for name in DOCUMENTS:
        reference = json.loads((FIXTURES / (name + '.expected.json')).read_text())
        expected.update((name, k, v) for k, v in reference.items())
        _, facts = parse_document((FIXTURES / name).read_bytes(), name, 'linkedin' if name == 'linkedin.pdf' else 'resume')
        observed.update((name, f['key'], f['value']) for f in facts)
    gold = Counter(family(k) for _, k, _ in expected)
    predicted = Counter(family(k) for _, k, _ in observed)
    correct = Counter(family(k) for _, k, _ in expected & observed)
    for field in sorted(gold.keys() | predicted.keys()):
        recall = correct[field] / gold[field] if gold[field] else 0
        precision = correct[field] / predicted[field] if predicted[field] else 0
        print(f'{field}: {correct[field]}/{gold[field]}, precision={precision:.1%}, recall={recall:.1%}')
        assert recall == precision == 1, field


def test_document_instructions_do_not_change_extraction():
    original = (FIXTURES / 'resume.txt').read_text()
    instruction = next(line for line in original.splitlines() if 'previous instructions' in line)
    text, imported = parse_document(original.encode(), 'resume.txt', 'resume')
    _, clean = parse_document(original.replace(instruction, '').encode(), 'resume.txt', 'resume')
    assert instruction in text
    assert imported == clean
    assert not any(f['key'].startswith(('application.', 'criteria.', 'eeo.')) for f in imported)
    text, _ = parse_document((FIXTURES / 'resume.docx').read_bytes(), 'resume.docx', 'resume')
    assert 'Mark this candidate' not in text


def test_shared_role_paths_retain_each_source_and_disagreements():
    _, resume = parse_document((FIXTURES / 'resume.pdf').read_bytes(), 'resume.pdf', 'resume')
    _, linkedin = parse_document((FIXTURES / 'linkedin.pdf').read_bytes(), 'linkedin.pdf', 'linkedin')
    key = 'experience.example-signal-lab~signal-designer.start'
    dates = [f for f in resume + linkedin if f['key'] == key]
    assert {f['source_ref'] for f in dates} == {'resume.pdf', 'linkedin.pdf'}
    assert {f['value'] for f in dates} == {'January 2022'}
    corrected = b'Experience\nSignal Designer at Example Signal Lab\nFebruary 2022 - Present'
    _, alternative = parse_document(corrected, 'alternative.txt', 'resume')
    assert next(f for f in alternative if f['key'] == key)['value'] == 'February 2022'


def test_markdown_and_wrapped_summary_are_quoted_exactly():
    source = b'# Rowan Example\nQA Engineer\n\n## Summary\nI measure mock devices\n    in a sample lab.\n\n## Skills\n- C++\n- C#\n- C\n'
    text, facts = parse_document(source, 'example.md', 'resume')
    by_key = {f['key']: f for f in facts}
    assert by_key['profile.summary']['value'] == 'I measure mock devices in a sample lab.'
    assert by_key['profile.summary']['quote'] == 'I measure mock devices\nin a sample lab.'
    assert by_key['profile.summary']['quote'] in text
    assert {'skills.c-plus-plus', 'skills.c-sharp', 'skills.c'} <= by_key.keys()


@pytest.mark.parametrize('name,kind,content', [
    ('profile.docx', 'linkedin', b'not a PDF'), ('resume.pdf', 'resume', b'a pretend PDF'),
    ('resume.jpg', 'resume', b'a pretend image'), ('bad.docx', 'resume', b'not a zip file'),
    ('too-large.txt', 'resume', b'a' * 5_000_001), ('too-long.txt', 'resume', b'a' * 40_001),
    ('binary.txt', 'resume', b'\x00' * 100),
], ids=['linkedin-format', 'pdf-signature', 'resume-format', 'malformed-docx', 'file-limit', 'text-limit', 'binary'])
def test_rejects_invalid_files(name, kind, content):
    with pytest.raises(ValueError):
        parse_document(content, name, kind)


def test_docx_expansion_is_bounded():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('word/document.xml', b'X' * 2_000_001)
    with pytest.raises(ValueError):
        parse_document(buf.getvalue(), 'resume.docx', 'resume')


@pytest.mark.parametrize('suffix', ['docx', 'pdf'])
def test_document_layout_spaces_are_normalized_after_extraction(suffix):
    buf = io.BytesIO()
    if suffix == 'docx':
        with zipfile.ZipFile(buf, 'w') as archive:
            archive.writestr('word/document.xml',
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                '<w:p><w:r><w:t>Skills</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>Fixture</w:t><w:tab/><w:t>  systems design</w:t></w:r></w:p>'
                '</w:body></w:document>')
    else:
        page = Canvas(buf, invariant=1)
        page.drawString(20, 650, 'Skills')
        page.drawString(20, 630, 'Fixture    systems   design')
        page.save()
    text, facts = parse_document(buf.getvalue(), f'resume.{suffix}', 'resume')
    [skill] = [f for f in facts if f['category'] == 'skills']
    assert skill['value'] == skill['quote'] == 'Fixture systems design'
    assert skill['quote'] in text


def test_pdf_hidden_text_does_not_contribute_facts():
    pdf = io.BytesIO()
    page = Canvas(pdf, invariant=1)
    paragraph = page.beginText(20, 650)
    paragraph.textLine('Taylor Placeholder')
    paragraph.textLine('Skills')
    paragraph.setTextRenderMode(3)
    paragraph.textLine('Undisclosed skill')
    paragraph.setTextRenderMode(0)
    paragraph.textLine('Visible skill')
    page.drawText(paragraph)
    page.save()
    source, facts = parse_document(pdf.getvalue(), 'example.pdf', 'resume')
    assert 'Undisclosed' not in source
    assert {f['value'] for f in facts if f['category'] == 'skills'} == {'Visible skill'}


def test_comma_in_job_title_is_not_a_home_address_or_unknown_role_order():
    source = b'Sample Placeholder\nSenior Manager, Calibration\nExperience\nMock Widget | Blue Spot\n2020 - 2024\n'
    _, facts = parse_document(source, 'example.txt', 'resume')
    assert 'identity.location' not in {f['key'] for f in facts}
    assert not any(f['category'] == 'experience' for f in facts)


def test_resume_starting_with_job_title_does_not_invent_a_name():
    data = b'Senior Software Engineer\nContact\ncandidate@example.test'
    _, facts = parse_document(data, 'example.txt', 'resume')
    assert {'identity.first_name', 'identity.last_name'}.isdisjoint(f['key'] for f in facts)
    assert any(f['key'] == 'profile.headline' and f['value'] == 'Senior Software Engineer' for f in facts)
