"""Match a question to a candidate's saved observation without generating an answer."""

from pydantic import Field

from .answer_facts import fact_value, semantic_question
from .claim_checker import Step
from .deck_answers import response_draft
from .intake_claims import valid_value
from .models import StrictModel


class Match(StrictModel):
    field_id: str
    fact_id: str


class Matches(StrictModel):
    matches: list[Match] = Field(max_length=16)


MATCH = Step('match_answer_facts', Matches,
             'Select at most one saved candidate fact per application question. Return its ID only if the '
             'entire saved value directly answers the question as written and could be used unchanged. '
             'Omit adjacent, ambiguous, conflicting, employer-specific or partial facts. Do not infer a '
             'proficiency level, years, type of work, recency, ownership, tool, or outcome. Omit a fact if the '
             'question asks for a different detail or format. The fact key is a topic, not extra evidence.',
             None, 850, 'structured_writing', 'CAREER_COVER_MODEL')


def matchable_questions(form, card, facts, fingerprint):
    if not facts or card.get('answer_fact_inputs') == fingerprint:
        return {}
    job, answers = card['job'], card['answers']
    targets = {}
    for field in form.fields:
        answer = answers[field.id]
        if (not answer.get('value') and answer['source'] in ('', 'draft unavailable')
                and (question := semantic_question(field, job))):
            targets[field.id] = question
            if len(targets) == 16:
                break
    return targets


def match_answer_facts(call, job, fields, targets, facts):
    if not targets:
        return {}
    by_id = {f['id']: f for f in facts}
    result = MATCH.run(call, dict(questions=targets, facts=[
        {k: f[k] for k in ('id', 'key', 'value')} for f in facts]))
    selected = {}
    for match in result.matches:
        selected.setdefault(match.field_id, set()).add(match.fact_id)
    answers = {}
    for field in fields:
        ids = selected.get(field.id, set())
        if field.id not in targets or len(ids) != 1 or not (fact := by_id.get(next(iter(ids)))):
            continue
        text = fact['value']
        if fact_value(field, job, text) and valid_value(field, text) and (answer := response_draft(field, fact)):
            answers[field.id] = answer
    return answers
