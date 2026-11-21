"""One column of selectable text, rendered from the same approved line order in both formats."""
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import getFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from .writing_documents import register_writing_fonts


def _pdf(paragraphs, title):
    register_writing_fonts()
    body = ParagraphStyle('Body', fontName='CareerSans', fontSize=10.5, leading=15, spaceAfter=4)
    heading = ParagraphStyle('Section', parent=body, fontName='CareerSansBold', fontSize=12.5,
                             spaceBefore=10, keepWithNext=True)
    story = []
    for text, is_heading in paragraphs:
        style = heading if is_heading else body
        glyphs = getFont(style.fontName).face.charToGlyph
        if any(ord(c) not in glyphs for c in text):
            raise ValueError('The PDF font cannot display a character in this document.')
        story.append(Paragraph(escape(text), style))
    buf = BytesIO()
    # Fix PDF metadata dates and document ID so the approved digest survives a rebuild.
    SimpleDocTemplate(buf, pagesize=letter, title=title, invariant=1, leftMargin=48,
                      rightMargin=48, topMargin=42, bottomMargin=42).build(story)
    return buf.getvalue()


def _docx(paragraphs):
    body = []
    for text, is_heading in paragraphs:
        before = 160 if is_heading else 0
        bold = '<w:b/>' if is_heading else ''
        keep = '<w:keepNext/>' if is_heading else ''
        body.append(f'<w:p><w:pPr>{keep}<w:spacing w:before="{before}" w:after="75"/></w:pPr>'
                    f'<w:r><w:rPr>{bold}<w:sz w:val="{25 if is_heading else 21}"/></w:rPr>'
                    f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')
    parts = {
        '[Content_Types].xml': (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/></Types>'),
        '_rels/.rels': (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>'),
        'word/document.xml': (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>' + ''.join(body) + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:top="840" w:right="960" w:bottom="840" w:left="960"/>'
            '</w:sectPr></w:body></w:document>'),
    }
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        for name, content in parts.items():
            # A bare filename would give this entry the current wall-clock time.
            archive.writestr(ZipInfo(name, (1980, 1, 1, 0, 0, 0)), content, compress_type=ZIP_DEFLATED)
    return stream.getvalue()


def resume_paragraphs(resume):
    """Headings appear only where a nonempty section begins. Contact lines lead the document."""
    previous = None
    paragraphs = []
    for line in resume['lines']:
        text, section = line['text'], line['section']
        if not line['grounded'] or not text.strip():
            raise ValueError('The tailored resume contains an empty or unsupported line.')
        if not text.isprintable() or not section.isprintable():
            raise ValueError('The tailored resume has a nonprinting character.')
        if section != previous and section != 'Contact':
            paragraphs.append((section, True))
        paragraphs.append((text, False))
        previous = section
    if not paragraphs:
        raise ValueError('A tailored resume needs at least one grounded line.')
    return paragraphs


def resume_text(lines):
    return '\n'.join(text for text, _ in resume_paragraphs({'lines': lines}))


def render_resume(resume, format='pdf'):
    paragraphs = resume_paragraphs(resume)
    if format == 'pdf':
        return _pdf(paragraphs, 'Resume')
    if format == 'docx':
        return _docx(paragraphs)
    raise ValueError('Choose PDF or DOCX for the resume.')


def render_cover(cover_letter, format='pdf'):
    sentences = cover_letter['sentences']
    if not sentences or any(not s['grounded'] for s in sentences):
        raise ValueError('The cover letter needs supported sentences.')
    paragraphs = [' '.join(s['text'] for s in sentences if s['paragraph_index'] == i)
                  for i in range(len(cover_letter['paragraphs']))]
    indices = [s['paragraph_index'] for s in sentences]
    if (indices != sorted(indices) or indices[0] != 0 or indices[-1] != len(paragraphs) - 1
            or not all(paragraphs) or paragraphs != cover_letter['paragraphs']
            or cover_letter.get('text', '\n\n'.join(paragraphs)) != '\n\n'.join(paragraphs)):
        raise ValueError('The cover letter paragraphs differ from the grounded sentences.')
    parts = [(text, False) for text in paragraphs]
    if format == 'docx':
        return _docx(parts)
    if format == 'pdf':
        return _pdf(parts, 'Cover letter')
    raise ValueError('Choose PDF or DOCX for the cover letter.')


def render_cover_pdf(cover_letter):
    return render_cover(cover_letter, 'pdf')
