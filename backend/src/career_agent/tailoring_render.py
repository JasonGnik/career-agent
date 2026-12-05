"""Render résumé text and PDFs for rubric checks."""
from io import BytesIO
from xml.sax.saxutils import escape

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
    # Fix PDF metadata dates and document ID for repeatable evaluation.
    SimpleDocTemplate(buf, pagesize=letter, title=title, invariant=1, leftMargin=48,
                      rightMargin=48, topMargin=42, bottomMargin=42).build(story)
    return buf.getvalue()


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
