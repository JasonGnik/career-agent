"""Structured writing, evidence checks and immutable PDF artifacts. No browser actions."""
import hashlib
import json
import re
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape
from pydantic import Field, field_validator
from .models import StrictModel
from .writing_models import TextEdit, WritingCitation
from .writing import apply_edits, checked_citations, numeric_values

class Line(StrictModel):
    text: str = Field(min_length=1, max_length=1300)
    citations: list[WritingCitation] = Field(min_length=1, max_length=5)
    claim_type: Literal['candidate','employer','framing'] = 'framing'

class Entry(StrictModel):
    heading: Line
    detail: Line | None = None
    bullets: list[Line] = Field(default_factory=list, max_length=6)

class Section(StrictModel):
    title: str = Field(min_length=1, max_length=60)
    entries: list[Entry] = Field(min_length=1, max_length=12)

class Documents(StrictModel):
    name: Line
    contact: Line
    sections: list[Section] = Field(min_length=1, max_length=7)
    cover_letter: list[Line] = Field(default_factory=list, max_length=5)
    summary: str = Field(min_length=1, max_length=600)

class TailoredMaterials(StrictModel):
    name: Line | None = None
    contact: Line | None = None
    cover_letter: list[Line] = Field(default_factory=list, max_length=5)
    cover_letter_citations: list[WritingCitation] = Field(default_factory=list,max_length=5,description='Resume evidence for factual claims retained in anchored base-letter edits.')
    cover_letter_edits: list[TextEdit] | None = Field(default=None, max_length=8, description='Preferred for base-letter adaptation: exact unique before/after replacements; omit cover_letter paragraphs when provided. Empty list preserves the base.')
    resume_edits: list[TextEdit] = Field(default_factory=list, max_length=3)
    summary: str = Field(min_length=1, max_length=600, description='One short sentence for the run history.')

    @field_validator('summary', mode='before')
    @classmethod
    def bound_summary(cls, value):
        if isinstance(value, str) and len(value) > 600:
            return value[:597].rstrip() + '...'
        return value


def validate_tailored_materials(raw, snapshot):
    draft = TailoredMaterials.model_validate(raw)
    if draft.cover_letter_edits is not None:
        base=snapshot.get('cover_letter_base')
        if not base or draft.cover_letter: raise ValueError('Anchored letter edits require a base and no regenerated paragraphs')
        letter,_=apply_edits(base['text'],draft.cover_letter_edits,snapshot['sources'],'cover_letter')
        paragraphs=[]
        for text in letter.split('\n\n'):
            if not text.strip(): continue
            # Unchanged paragraphs retain their original exact source citation.
            citations=[WritingCitation(source_id=base['source_id'],quote=text)] if text in base['text'] else [c for edit in draft.cover_letter_edits if edit.after and edit.after in text for c in edit.citations]
            if text in base['text'] and len(text.strip())<40:
                from .writing_store import writing_evidence
                excerpt=next((e for e in writing_evidence(base) if text in e['quote']),None)
                if excerpt: citations=[WritingCitation(source_id=base['source_id'],evidence_id=excerpt['evidence_id'])]
            if not citations: raise ValueError('Changed paragraph needs an anchored edit citation')
            paragraphs.append(Line(text=text,citations=(draft.cover_letter_citations+citations)[:5]))
        draft.cover_letter=paragraphs
    if bool(draft.cover_letter) != snapshot['include_cover_letter']:
        raise ValueError('Cover-letter presence does not match request')
    if draft.resume_edits and not snapshot['tailor_resume']:
        raise ValueError('Resume edits require an explicit tailoring request')
    if draft.cover_letter and (draft.name is None or draft.contact is None):
        raise ValueError('A cover letter needs a source-backed name and contact line')
    def header_words(text):
        return ' '.join(re.sub(r'[●•·|]', ' ', text).split())

    original = header_words(snapshot['resume_base']['text'])
    for header in (draft.name, draft.contact):
        if header:
            validate_line(header, snapshot, 'candidate')
            if header_words(header.text) not in original:
                raise ValueError('Use the name and contact wording exactly as it appears in the base resume')
    for paragraph in draft.cover_letter:
        validate_line(paragraph, snapshot, 'any')
    resume, changes = apply_edits(
        snapshot['resume_base']['text'], draft.resume_edits, snapshot['sources'], 'resume',
    )
    if any(not change['after'].strip() or '\n' in change['after'] or '\n' in change['before']
           for change in changes):
        raise ValueError('Propose individual wording replacements within a single resume line')
    return draft, resume, changes


class Issue(StrictModel):
    location: str
    severity: Literal['blocker','major','minor']
    problem: str
    evidence: str
    improvement: str

class Review(StrictModel):
    factual_pass: bool
    ready_for_user_review: bool
    issues: list[Issue] = Field(max_length=15)
    assessment: dict[str, str] = Field(description='Explain relevance, specificity, clarity, credibility, economy and document purpose. No unexplained scores.')


def lines(doc):
    yield doc.name; yield doc.contact
    for section in doc.sections:
        for entry in section.entries:
            yield entry.heading
            if entry.detail: yield entry.detail
            yield from entry.bullets
    yield from doc.cover_letter


def validate_line(line, snapshot, basis):
    citations = checked_citations(line.citations, snapshot['sources'], basis=basis)
    candidate_claim=line.claim_type=='candidate' or bool(re.search(r"\b(?:I|my|we|our)\b|^(?:Led|Built|Managed|Delivered|Developed|Implemented|Achieved|Worked|Launched|Increased|Reduced)\b",line.text,re.I))
    motivation = line.claim_type == 'framing' and re.search(r"\bI(?:['’]m| am) applying\b|\bI (?:want|hope|believe)\b|\bI(?:['’]d| would) welcome\b", line.text, re.I)
    # Customer experience is an employer/product goal, not candidate tenure.
    factual_text=re.sub(r"\bcustomer experience\b", "customer service", line.text, flags=re.I)
    factual = re.search(r"\b(?:my|our|I bring|I offer|I[\x27’]d bring)\b[^.!?\n]{0,100}\b(?:experience|expertise|background|track record|a record|skills|qualifications)\b|\bI (?:\w+ed|have|led|built|ran|hold|know|can)\b|\bI['’]ve\b|\bI am (?!applying\b|interested\b)", factual_text, re.I)
    if motivation and not factual:
        candidate_claim = False
    if basis=='any' and candidate_claim:
        candidate=[c for c in citations if c['source_kind'] in ('uploaded_resume','user_resume_variant')]
        if not candidate: raise ValueError('Candidate qualifications require resume evidence, not employer or draft text. Paragraph: '+line.text[:400])
        if line.claim_type=='employer': raise ValueError('Employer statement cannot assert candidate qualifications')
        citations=candidate
    elif basis=='any' and line.claim_type=='employer':
        if any(c['source_kind'] not in ('company_evidence','job_description') for c in citations):
            raise ValueError('Employer statements require employer evidence')
    # The reviewer checks whether a number still describes the same scope and outcome.
    def values(text):
        return {value.rstrip('+') for value in numeric_values(text)}

    # Digits inside the exact employer name are identity, not achievement metrics.
    employer=snapshot.get('job',{}).get('company','')
    numeric_text=line.text.replace(employer,'[employer]') if employer else line.text
    short_name=employer.split()[0] if employer else ''
    if re.fullmatch(r'\d+(?:[:.-]\d+)+',short_name):
        numeric_text=re.sub(r'(?<!\w)'+re.escape(short_name)+r'(?!\w)','[employer]',numeric_text)
    missing = values(numeric_text) - values('\n'.join(citation['quote'] for citation in citations))
    if missing:
        raise ValueError(f'Unsupported numbers {sorted(missing)} in {line.text!r}')


def validate_documents(raw, snapshot):
    doc=Documents.model_validate(raw)
    if bool(doc.cover_letter)!=bool(snapshot['include_cover_letter']):
        raise ValueError('Cover-letter presence does not match request')
    for line in lines(doc):
        basis = 'any' if any(line is paragraph for paragraph in doc.cover_letter) else 'candidate'
        validate_line(line, snapshot, basis)
    source=snapshot['resume_base']['text']
    rendered='\n'.join(l.text for l in lines(doc) if not any(l is p for p in doc.cover_letter))
    # Contact information cannot be silently invented or lost in restructuring.
    emails=set(re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',source))
    if not emails.issubset(set(re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',rendered))):
        raise ValueError('Resume lost source email address')
    return doc


def document_text(doc):
    resume=[doc.name.text,doc.contact.text]
    for section in doc.sections:
        resume.append(section.title)
        for entry in section.entries:
            resume.append(entry.heading.text)
            if entry.detail:resume.append(entry.detail.text)
            resume.extend('- '+line.text for line in entry.bullets)
    return '\n'.join(resume),'\n\n'.join(p.text for p in doc.cover_letter)


def register_writing_fonts():
    """Use the same bundled, embeddable fonts on every writing path."""
    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    fonts = Path(reportlab.__file__).parent / "fonts"
    for name, filename in (("CareerSans", "Vera.ttf"), ("CareerSansBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(fonts / filename)))


def render_documents(root, run_id, job, doc, review, snapshot, *, version_id=None, tailored_resume_text=None):
    register_writing_fonts()
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_LEFT
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, KeepTogether, Table, TableStyle
    from reportlab.lib.pagesizes import letter
    from pypdf import PdfReader
    folder=Path(root)/'materials'/hashlib.sha256(job['id'].encode()).hexdigest()[:16]/(version_id or run_id)
    folder.mkdir(parents=True,exist_ok=False)
    folder.chmod(0o700)
    clean=lambda text:escape(text.replace('–','-').replace('—',' - ').replace('‑','-').replace('●',''))
    body=ParagraphStyle('body',fontName='CareerSans',fontSize=10,leading=13,spaceAfter=5,textColor=colors.HexColor('#172432'))
    heading=ParagraphStyle('heading',parent=body,fontName='CareerSansBold',fontSize=10.5,spaceBefore=9,spaceAfter=5)
    title=ParagraphStyle('title',parent=body,fontName='CareerSansBold',fontSize=21,leading=24,spaceAfter=5)
    entry_style=ParagraphStyle('entry',parent=body,fontName='CareerSansBold',spaceAfter=3)
    bullet=ParagraphStyle('bullet',parent=body,leftIndent=10,firstLineIndent=-8,spaceAfter=4)
    paths = {}
    if isinstance(doc, Documents):
        story=[Paragraph(clean(doc.name.text),title),Paragraph(clean(doc.contact.text),body)]
        for section in doc.sections:
            for i,entry in enumerate(section.entries):
                first=[]
                if i==0:first.append(Paragraph(clean(section.title.upper()),heading))
                parts=entry.heading.text.rsplit(' | ',1)
                if len(parts)==2 and re.search(r'\b(?:19|20)\d{2}\b',parts[1]):
                    date_style=ParagraphStyle('date',parent=body,fontSize=9,leading=12,alignment=2)
                    row=Table([[Paragraph(clean(parts[0]),entry_style),Paragraph(clean(parts[1]),date_style)]],colWidths=[402,130])
                    row.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0),('TOPPADDING',(0,0),(-1,-1),0),('BOTTOMPADDING',(0,0),(-1,-1),3)]))
                    first.append(row)
                else:first.append(Paragraph(clean(entry.heading.text),body if section.title.casefold()=='skills' else entry_style))
                if entry.detail:first.append(Paragraph(clean(entry.detail.text),body))
                if entry.bullets:first.append(Paragraph('- '+clean(entry.bullets[0].text),bullet))
                story.append(KeepTogether(first))
                story.extend(Paragraph('- '+clean(line.text),bullet) for line in entry.bullets[1:])
        resume_path=folder/'resume.pdf'
        SimpleDocTemplate(str(resume_path),pagesize=letter,rightMargin=40,leftMargin=40,topMargin=34,bottomMargin=34,title=f"{doc.name.text} - Resume",author=doc.name.text).build(story)
        paths['resume']=resume_path
    elif tailored_resume_text:
        # The writer already validated the exact anchored edits against the source.
        resume_path = folder / 'resume.pdf'
        story = [Paragraph(escape(line), body) for line in tailored_resume_text.splitlines() if line.strip()]
        SimpleDocTemplate(str(resume_path), pagesize=letter, title='Resume').build(story)
        paths['resume'] = resume_path
    if doc.cover_letter:
        cover_style=ParagraphStyle('letter',parent=body,fontSize=11,leading=15,spaceAfter=8)
        story=[Paragraph(clean(doc.name.text),title),Paragraph(clean(doc.contact.text),body),Spacer(1,20),Paragraph(clean(job['company']),entry_style),Paragraph(clean(job['title']),body),Spacer(1,12),Paragraph('Dear hiring team,',cover_style)]
        # Greeting/signature belong to the template, even if the model repeats a standalone sign-off.
        story.extend(Paragraph(clean(line.text),cover_style) for line in doc.cover_letter
                     if line.text.strip().lower().rstrip(',') not in ('sincerely', 'best regards', 'kind regards'))
        story.extend([Paragraph('Sincerely,',cover_style),Paragraph(clean(doc.name.text),cover_style)])
        paths['cover_letter']=folder/'cover-letter.pdf'
        SimpleDocTemplate(str(paths['cover_letter']),pagesize=letter,rightMargin=50,leftMargin=50,topMargin=44,bottomMargin=44,title=f"{doc.name.text} - Cover Letter",author=doc.name.text).build(story)
    manifest={'run_id':run_id,'artifact_version':folder.name,'job_id':job['id'],'status':'pending_user_review','source_resume':snapshot['resume_base']['source_id'],
              'source_snapshot_sha256':hashlib.sha256(json.dumps(snapshot,sort_keys=True).encode()).hexdigest(),'documents':{},'review':review}
    for kind,path in paths.items():
        pdf=PdfReader(path);text='\n'.join(p.extract_text() or '' for p in pdf.pages)
        if not text.strip():raise ValueError('Generated PDF has no extractable text')
        if kind=='cover_letter' and len(pdf.pages)!=1:
            raise ValueError('Cover-letter layout overflow: expected one page; shorten the letter before use')
        manifest['documents'][kind]={'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'pages':len(pdf.pages),'bytes':path.stat().st_size}
        (folder/(kind+'.txt')).write_text(text, encoding='utf-8')
    (folder/'source.json').write_text(doc.model_dump_json(indent=2), encoding='utf-8')
    (folder/'manifest.json').write_text(json.dumps(manifest,indent=2), encoding='utf-8')
    for path in folder.iterdir():path.chmod(0o600)
    return manifest
