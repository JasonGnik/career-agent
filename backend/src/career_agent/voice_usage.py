"""Paid-tier estimates from live provider reports, separate from Finder's budget."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from .applications import _write
from .models import StrictModel
from .store import now
from .voice_provider import MODELS

Count = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]


class Modality(BaseModel):
    modality: str
    tokenCount: Count = 0


class Gemini(BaseModel):
    promptTokenCount: Count
    toolUsePromptTokenCount: Count = 0
    responseTokenCount: Count = 0
    thoughtsTokenCount: Count = 0
    promptTokensDetails: list[Modality] = []
    responseTokensDetails: list[Modality] = []

    def totals(self):
        # https://aistudio.google.com/docs/pricing#gemini-4-live
        incoming = sum(d.tokenCount for d in self.promptTokensDetails if d.modality == 'AUDIO')
        outgoing = sum(d.tokenCount for d in self.responseTokensDetails if d.modality == 'AUDIO')
        inputs = self.promptTokenCount + self.toolUsePromptTokenCount
        output = self.responseTokenCount + self.thoughtsTokenCount
        price = None
        if (incoming <= self.promptTokenCount and outgoing <= self.responseTokenCount
                and (self.promptTokensDetails or not self.promptTokenCount)
                and (self.responseTokensDetails or not self.responseTokenCount)):
            price = ((inputs - incoming) * .75 + incoming * 3
                     + (output - outgoing) * 4.50 + outgoing * 12) / 1e6
        return inputs, output, price


class Tokens(BaseModel):
    text_tokens: Count = 0
    audio_tokens: Count = 0


class Input(Tokens):
    cached_tokens: Count = 0
    cached_tokens_details: Tokens = Tokens()


class OpenAI(BaseModel):
    input_tokens: Count
    output_tokens: Count
    input_token_details: Input = Input()
    output_token_details: Tokens = Tokens()

    def totals(self, transcription):
        # https://developers.openai.com/api/docs/pricing
        # https://developers.openai.com/api/docs/models/gpt-4o-mini-transcribe
        i, o = self.input_token_details, self.output_token_details
        c = i.cached_tokens_details
        price = None
        if i.text_tokens + i.audio_tokens == self.input_tokens:
            if transcription:
                price = (i.text_tokens * 1.25 + i.audio_tokens * 3 + self.output_tokens * 5) / 1e6
            elif (o.text_tokens + o.audio_tokens == self.output_tokens and c.text_tokens + c.audio_tokens == i.cached_tokens
                  and c.text_tokens <= i.text_tokens and c.audio_tokens <= i.audio_tokens):
                price = ((i.text_tokens - c.text_tokens) * .6 + (i.audio_tokens - c.audio_tokens) * 10
                         + c.text_tokens * .06 + c.audio_tokens * .30 + o.text_tokens * 2.4 + o.audio_tokens * 20) / 1e6
        return self.input_tokens, self.output_tokens, price


class Report(StrictModel):
    call_id: UUID
    provider: Literal['gemini', 'openai']
    sequence: Count
    usage: Gemini | OpenAI | None = None
    transcription: bool = False

    @model_validator(mode='after')
    def check_report(self):
        if (self.sequence == 0) != (self.usage is None):
            raise ValueError('Start at zero, then send usage for each generation.')
        if self.usage and isinstance(self.usage, Gemini) != (self.provider == 'gemini'):
            raise ValueError('Unexpected usage format for this provider.')
        return self


def record_usage(store, scope, report):
    key = str(report.call_id)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        previous = store.get(scope, 'voice_usage', key) or {}
        if previous and previous['model'] != MODELS[report.provider]:
            raise ValueError('A call cannot switch models.')
        if report.sequence <= previous.get('sequence', -1):
            return
        incoming = outgoing = 0
        price = None
        if report.usage:
            if isinstance(report.usage, Gemini):
                incoming, outgoing, price = report.usage.totals()
            else:
                incoming, outgoing, price = report.usage.totals(report.transcription)
        if previous.get('sequence') and previous['cost_usd'] is None:
            price = None
        if price is not None:
            price = round((previous.get('cost_usd') or 0) + price, 8)
        summary = dict(
            model=MODELS[report.provider], sequence=report.sequence,
            input_tokens=previous.get('input_tokens', 0) + incoming,
            output_tokens=previous.get('output_tokens', 0) + outgoing,
            cost_usd=price,
            partial=previous.get('partial', False) or report.sequence > previous.get('sequence', -1) + 1,
        )
        _write(db, scope, 'voice_usage', key, summary, now())
