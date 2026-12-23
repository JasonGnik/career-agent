"""Candidate-selected letters are independent of writing materials."""
import hashlib
import io
import re
from typing import Literal

from pydantic import Field
from pypdf import PdfReader, PdfWriter

from .models import StrictModel


class LetterChoice(StrictModel):
    mode: Literal['legacy', 'none', 'blank', 'pdf', 'text']
    optional: bool = Field(default=False, strict=True)
    text: str = Field(default='', max_length=12000)


class LetterPolicy(LetterChoice):
    pdf_sha256: str = Field(default='', pattern=r'^(?:[a-f0-9]{64})?$')

    @property
    def has_pdf(self):
        return bool(self.pdf_sha256)

    @property
    def revision(self):
        if self.mode != 'legacy':
            return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def public(self):
        return dict(self.model_dump(exclude={'pdf_sha256'}), has_pdf=self.has_pdf)

    def wants(self, required):
        return self.mode in ('blank', 'pdf', 'text') and (required or self.optional)

    def render(self, job):
        if self.mode != 'text':
            return ''
        slots = {'role': job.get('title') or '', 'company': job.get('company') or ''}
        return re.sub(r'\{(role|company)\}', lambda match: slots[match[1]], self.text)

    def pdf(self, store):
        if self.mode == 'blank':
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            buffer = io.BytesIO()
            writer.write(buffer)
            return buffer.getvalue()
        if self.mode == 'pdf' and self.has_pdf:
            from .deck_intake import private_apply_path
            path = private_apply_path(store, 'apply-documents', self.pdf_sha256, 'cover-letter.pdf')
            if path.is_file() and not path.is_symlink():
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() == self.pdf_sha256:
                    return content
        raise ValueError('Choose a blank page or upload your PDF again.')


def get_policy(store, scope):
    row = store.get(scope, 'settings', 'letter_policy')
    return LetterPolicy.model_validate(row['choice'] if row else {'mode': 'legacy'})


def save_choice(store, scope, choice, *, pdf=None):
    previous = get_policy(store, scope)
    digest = previous.pdf_sha256
    if pdf is not None:
        from .apply_deck import save_pdf
        try:
            reader = PdfReader(io.BytesIO(pdf))
            if not pdf.startswith(b'%PDF-') or reader.is_encrypted or not reader.pages:
                raise ValueError
        except Exception:
            raise ValueError('Choose a valid, unencrypted PDF with at least one page.') from None
        choice = LetterChoice(mode="pdf", optional=choice.optional, text=previous.text)
        save_pdf(store, pdf)
        digest = hashlib.sha256(pdf).hexdigest()
    policy = LetterPolicy(**choice.model_dump(), pdf_sha256=digest)
    if policy.mode == 'pdf' and not policy.has_pdf:
        raise ValueError('Upload a PDF first.')
    if policy.mode == 'text' and not policy.text.strip():
        raise ValueError('Enter your cover letter first.')
    store.put(scope, 'settings', 'letter_policy', {'choice': policy.model_dump()})
    return policy
