"""Compose first-person screening answers and check their factual details."""
import re

from pydantic import Field, ValidationError

from .claim_checker import Step
from .models import StrictModel
from .writing_structured import IncompleteStructuredResponse


class ProseAnswer(StrictModel):
    fact_ids: list[str] = Field(description='Cite profile evidence supporting this response.')
    text: str = Field(max_length=2400, description='Final answer, or empty if unsupported.')


class Response(StrictModel):
    field_id: str
    answer: ProseAnswer


class Responses(StrictModel):
    responses: list[Response]


class Audit(StrictModel):
    supported_indices: list[int]


WRITE_ANSWERS = Step('draft_apply_answers', Responses,
    """Answer each application question directly as the applicant. Include optional questions when
supported. Read each question with its description. Respect requested length, including guidance.
Otherwise 40 to 80 words. Use first person. Write the way you would speak to a smart future teammate.
Keep sentences short enough to say aloud. Cite profile IDs in fact_ids only.

For a question about interest or motivation, always propose an answer grounded in this employer's
work and one related experience. The applicant will review it. No prior statement of interest is required.
Why here? Start with a specific choice you would like to make in THIS job. Would you do A or B?
Explain which, why the difference matters to one person, and what about this employer makes the
choice interesting. If the applicant is changing fields, the interest can be new. Use at most ONE
short sentence of past work: I plus the exact words of a relevant action from the source. No other
biography, credentials, habits, disclaimers or lessons. Spend the remaining words on a hypothetical
case and the consequences of your choice. Use IF: do not assume employer or customer behavior.
For daily motivation, describe the moment you'd look forward to, give a concrete task, say why.
For an accomplishment, tell one story. Who needed what? What did you do about it? What changed?
For a technical answer show the method. For a judgment make the call and explain its cost.

Keep scope exact. Don't combine projects. No invented outcomes, dates, preferences, rankings or
negatives. Cite dates for recent work and cite the same project for follow-ups. Voice samples are
only for rhythm. The posting supports employer claims only. Omit an answer that needs missing facts.
Cut the pitch, job recap, rehearsed contrasts, jargon and any sentence restating another.""",
    None, 2400, 'structured_writing', 'CAREER_COVER_MODEL')
EDIT = Step('edit_apply_answers', Responses,
    """A good answer would make a hiring manager want to keep talking. Revise these first-person
drafts once. Return only finished answers and their original supporting IDs.
First cut what the question didn't ask for. Keep the strongest specific detail and make every line
earn its place. Use the applicant's vocabulary. No reference to the posting or evidence.
For employer interest trade generic interest for a surprising, defensible choice in this role.
Give a specific reason to choose this company. What would the user, client or team notice?
Make any assumptions conditional. Keep background to I plus an exact short action from one quote.
For daily motivation say what I'd look forward to, not what I enjoy or have learned.
For a story keep one example, actor, decision, method, documented outcome. Do not pad a weak fit.
Do not add context, results or frequency. Never treat separate projects as one or assert their order.
Preserve numeric bounds. Speak to each part of the question and meet its length guidance.
Leave unsupported past facts out. Keep proposed first-person interest in this work, even if new.""",
    None, 2400, 'structured_writing', 'CAREER_COVER_MODEL')


# Short screening answers need evidence checks but seldom benefit from another writing pass.
ESSAY_WORDS = 35


def edit_answers(call, draft, context, editor=EDIT):
    questions = context['questions']
    originals = {r.field_id: r.answer for r in draft.responses
                 if r.field_id in questions and len(r.answer.text.split()) >= ESSAY_WORDS}
    if not originals:
        return
    cited = {key for answer in originals.values() for key in answer.fact_ids}
    try:
        edited = editor.run(call, dict(
            posting=context['posting'], facts=[f for f in context['facts'] if f['id'] in cited],
            questions={k: questions[k] for k in originals},
            drafts={k: v.model_dump() for k, v in originals.items()}))
    except (ValidationError, IncompleteStructuredResponse):
        # The original must still pass the full audit.
        return
    drafts = {r.field_id: r for r in draft.responses}
    for row in edited.responses:
        original = originals.get(row.field_id)
        if original and set(row.answer.fact_ids) <= set(original.fact_ids):
            drafts[row.field_id] = row
    draft.responses = list(drafts.values())


class Verification(StrictModel):
    index: int
    comparison: str = Field(description='Check the riskiest claim against the exact source in one short sentence.')
    unsupported: str = Field(description='Quote any unsupported words or return an empty string.')


class Verifications(StrictModel):
    results: list[Verification]


VERIFY = Step('verify_answer_details', Verifications,
    """Independently verify every answer. Return one result per index. Read for small factual changes,
including implications a hiring manager could reasonably take away. No benefit of the doubt.
Compare EACH past action, project, date, extent, modifier and outcome to that answer's cited
facts. Joining a project is not joining the employer. Presenting does not imply running the meeting.
Do not infer a habit, a lesson, a preference, how often something happened, or a lack of experience.
Check statements about the employer or its customers against the posting. Flag assumptions presented
as facts even when plausible. Distinguish a work arrangement from an employer and a degree from a
work setting. Catch unsupported generalizations about costs, behavior or frequency and any implied
personal ranking. A source fragment starting with a past-tense verb is an action by the applicant.
Ignore style. Return unsupported words only for factual problems. Deliberately leave unsupported
empty for plans, recommendations, future interest, opinions, hypotheticals and their implications.""",
    None, 1000, 'writing_review', 'CAREER_COVER_MODEL')


def verify_details(call, rows, posting, facts, issues, repairable):
    ready = [r for r in rows if not issues[r['index']] and len(r['text'].split()) >= ESSAY_WORDS]
    if not ready:
        return
    cited = {key for row in ready for key in row['fact_ids']}
    review = VERIFY.run(call, dict(posting=posting, facts=[f for f in facts if f['id'] in cited], units=ready))
    for row in ready:
        i = row['index']
        checks = [v for v in review.results if v.index == i]
        if len(checks) != 1:
            issues[i] = 'The answer could not be verified.'
        elif checks[0].unsupported.strip():
            repairable.add(row['target'])
            issues[i] = checks[0].comparison or 'An unsupported claim remains in the answer.'


DAILY = Step('draft_apply_answers', Responses,
    """What would make an ordinary day in this job satisfying? Write as the applicant.
Start with "I'd look forward to" followed by a specific small success. Tell the person reading
exactly what someone could do afterwards. Explain why that change would make the work rewarding.
Stay with the same example in three plain sentences, unless asked for a different length.
Write confidently in the conditional. Cut probably, I think, invented dialogue, slogans and hedges.
No claims about present preferences, history, employer practices or what users normally do.
No biography, job summary or closing pitch. Leave fact_ids empty.""",
    None, 1000, 'structured_writing', 'CAREER_COVER_MODEL')


INTEREST = Step('draft_apply_answers', Responses,
    """Draft an application answer as the applicant. The question asks why I want to do this work.
Use the profile as background only. Return an empty fact_ids array. Write a proposal, not a bio.
This is a new aspiration. Omit all past and present biography, experience, lessons, habits, favorites,
qualifications, claims of missing experience, and claims about what the employer or customers do.
Stay in the first person and in the future. Use natural contractions. Answer WHY here directly.
Avoid saying which team owns a process. Never invent a team name. Name the product or service.
Put me in a hypothetical moment. If something came up, what would I do? Use short vivid details.
Answer directly with a reason to choose this employer specifically. Do not restate the job title.
Why would I personally want that responsibility? Who could benefit, and what would change for them?
Write a few plain sentences. No jargon, mission summary, staged dilemmas or closing pitch.
For longer fields follow the length guidance. Develop the same idea with one difficulty and how I
would find out whether my approach worked. Make every assumption conditional.
If the question requires past experience, omit it.""",
    None, 2400, 'structured_writing', 'CAREER_COVER_MODEL')


POLISH = Step('edit_apply_answers', Responses,
    """Rewrite for a discerning applicant. This is a note to a future colleague. A hiring manager
should learn why I want this company's work, and what I would care enough to get right.
Try deleting the first and last sentences. Find one detail in the middle that makes this answer
different. Build from there. Speak plainly in first person. Prefer a live question or a specific
choice to an abstract opinion. Use contractions, vary sentence length, leave space between paragraphs.
Don't mention the posting, summarize duties, repeat the question or praise the company.
Cut slogans, rehearsed contrasts, disclaimers, time-of-day scenes and stock endings. One example
is enough. End on the effect that would make this work worthwhile for me. For typical fields use
three sentences. Meet explicit length guidance, including suggested ranges, without padding.
Use conditional language for every assumption. No facts about customer behavior or resources.
No named teams, invented numbers, career history, previous beliefs or habitual preferences.
Keep the answer entirely prospective. Return empty fact_ids.""",
    None, 1800, 'structured_writing', 'CAREER_COVER_MODEL')


BRIEF = Step('edit_apply_answers', Responses,
    """Rewrite as a short note to a future coworker. Give one personal reason to choose this employer.
Keep the one useful example. Drop the setup, close and everything that sounds like recruiting copy.
Write 45 to 75 words of plain English. Three sentences. Use a contraction. Get to the point.
The first sentence must name something specific about the work here. The next two should make
clear why that detail matters to me through a choice I would make for someone else.
No assertions about customers or employer practices. Use if. Don't name teams or infer past work.
No biography or credentials. Return empty fact_ids.""",
    None, 1000, 'structured_writing', 'CAREER_COVER_MODEL')


CHECK_INTEREST = Step('check_apply_card', Audit,
    """Read each answer as a skeptical employer. Include its index in supported_indices only if it
answers the full question in first person, gives a specific reason for interest and stays prospective.
Require every fact about this employer, product, team, customers or role to follow from the posting.
Reject asserted ownership or reporting relationships. Reject ANY claim about the applicant's history,
experience, credentials, personal habits or existing preferences. This is a proposal. I would like to
do something is fine, as are clearly hypothetical examples. Require concrete, natural wording and
respect length guidance. Reject job summaries, repeated ideas, canned openings and generic praise.""",
    None, 400, 'writing_review', 'CAREER_COVER_MODEL')


def check_plans(call, draft, context, posting, rows, issues, local_issue):
    """Check proposals against the role without using the profile to justify a new intention."""
    def review(candidates):
        valid = [r for r in candidates if not issues[r['index']]]
        if not valid:
            return
        approved = CHECK_INTEREST.run(call, dict(posting=posting, units=valid)).supported_indices
        for row in valid:
            if row['index'] not in approved:
                issues[row['index']] = 'The proposal could not be verified against the role.'
        verify_details(call, valid, posting, [], issues, set())

    review(rows)
    rejected = {r['target']: r for r in rows if issues[r['index']] and r['text']}
    if not rejected:
        return
    for editor in (BRIEF, POLISH):
        targets = {k: v for k, v in rejected.items() if issues[v['index']]}
        if editor is BRIEF:
            targets = {k: v for k, v in targets.items() if len(v['text'].split()) > 100 and not re.search(
                r'\b(?:words?|characters?|sentences?|paragraphs?|lines?)\b', v['question'], re.I)}
        if not targets:
            continue
        batch = Responses(responses=[r for r in draft.responses if r.field_id in targets])
        edit_answers(call, batch, context, editor)
        changes = []
        for response in batch.responses:
            row = targets[response.field_id]
            text = response.answer.text
            if text and text != row['text'] and not response.answer.fact_ids:
                issues[row['index']] = local_issue(response.field_id, text, [])
                changes.append(dict(row, text=text))
        review(changes)
        for row in changes:
            if not issues[row['index']]:
                targets[row['target']].update(row)
