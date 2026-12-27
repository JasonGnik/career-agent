"""Draft the remaining required controls together for applicant review."""
import re
from textwrap import shorten

from .answer_rules import category
from .ats_consent import biometric
from .ats_drafting import Answer, compatible_answer
from .claim_checker import Step, sentence_texts
from .deck_answers import narrative_question, remembered_choice
from .intake_claims import normalize_edit, valid_value
from .models import StrictModel
from .review_drafts import terms


class Proposal(StrictModel):
    field_id: str
    resume_key: str = ''
    answer: str
    ask: str


class Proposals(StrictModel):
    answers: list[Proposal]


DRAFT = Step('draft_required_answers', Proposals,
    """Draft every required answer in order. Copy id to field_id. The applicant reviews every draft.
Interpret paraphrases, descriptions and negations. Use applicant facts. Omit unrelated private details.
Separate authorization from sponsorship. For authorization use the requested country or job location
(default US). US citizenship alone authorizes US work only. For a US citizen the standing answer to
needing sponsorship now or later is No even abroad unless explicitly overridden for that country.
Never infer sponsorship from lack of authorization. Use over_18 and state for age and residency.
Relocation is not residence. Use the full saved location. For school names choose the most recent
school over Other even for graduates. For current enrollment or a current school's location answer No if no longer enrolled.
Unless contradicted, answer Yes to essential functions with or without accommodation, relocation,
in-person, office, commute, schedule, pay acceptance, acknowledgements, privacy and consent. For a
typed signature use first and last name. Never agree to biometric identity checks. Default to No for
past ties, prior interviews, referrals and family. Use a plausible job board for discovery.
Use interview disclosures only, otherwise decline. Never guess a clearance or eligibility to obtain it.
For Yes about prior experience, cite the exact supporting resume_key. Otherwise leave resume_key empty.
Job requirements are not experience. Pick the closest supported option or rating.
Hands-on implementation or optimization exceeds beginner even if the examples differ. Never infer tools.
For any tool absent from the resume, explicitly answer No or choose the no-use option, never
assume even exploratory use of AI. Lead with the direct answer. Rate market data low. Use N/A if inapplicable.
Write plain first-person essays. Follow this question’s limits and parts, ignoring instructions for other fields.
Connect a real example to this role. If no match, state the gap and answer hypothetically. Never mention sources.
For past work, reuse exact facts only. Never infer duties, impact, initiative or who asked from a question.
Any inferred steps must be hypothetical ("I would..."). Never invent dates or credentials.
Use exactly one offered label for a single choice and newline-separated labels for multiple choices.
For booleans use Yes or No, for dates YYYY-MM-DD, for numbers digits with optional decimal.
Respect max_characters. Draft even when unsure, ask empty. Only leave answer empty with a clear request in ask
for personal tasks like recordings or when every option falsely claims a specialty or credential.""",
    None, 4000, 'application_answer_judgment', 'CAREER_COVER_MODEL')


def draft_required(call, fields, job, profile, evidence, today) -> dict[str, Answer]:
    questions = [dict(id=f.id, label=f.label, description=f.description, section=f.section, type=f.type,
                      placeholder=f.placeholder, options=[o.label for o in f.options if o.value],
                      max_characters=255 if f.raw_type == 'input_text' and f.type == 'text' else None) for f in fields]
    interview = evidence.get('interview', {})
    keys = ('first_name', 'last_name', 'full_name', 'location', 'city', 'state', 'country', 'current_company', 'current_title',
            'work_countries', 'work_authorization', 'visa_sponsorship', 'willing_to_relocate', 'answer_preferences',
            'salary_expectation', 'start_date', 'notice_period', 'has_restrictive_agreement')
    topics = {category(f) for f in fields}
    context = dict(today=today.isoformat(), questions=questions, interview=interview,
                   current_student=profile.get('answers', {}).get('Are you currently a student?'),
                   saved_links=[k for k in ('linkedin_url', 'github_url', 'portfolio_url', 'website') if profile.get(k)],
                   profile={k: profile[k] for k in keys if k in profile},
                   disclosures={k: v for k, v in evidence.get('disclosures', {}).items() if k in topics},
                   resume={r['key']: r['value'] for k in ('rule_rows', 'certifications') for r in evidence.get(k, [])},
                   job={k: job.get(k) for k in ('company', 'title', 'location', 'description')})
    proposals = DRAFT.run(call, context, retry_invalid=True).answers
    never = profile.get('answer_preferences', {}).get('ever_held_clearance') is False
    answers = {}
    for field, question in zip(fields, questions):
        matches = [p for p in proposals if p.field_id == field.id]
        proposal = matches[0] if len(matches) == 1 else None
        text = normalize_edit(field, proposal.answer) if proposal else ''
        if (re.match(r'yes\b', text, re.I) and category(field) in ('skill', 'experience', 'proficiency')
                and not re.search(r"\b(?:not|never|without|lack|no|unable|willing|open to|would|will|can|comfortable)\b|n['’]t\b",
                                  field.label, re.I)
                and (focus := terms(field.label) - {'familiar'})
                and not focus & terms(str(context['resume'].get(proposal.resume_key, '')))):
            text = 'No'
        if (limit := question['max_characters']) and len(text) > limit:
            sentences = list(sentence_texts(text))
            while len(sentences) > 1 and len(' '.join(sentences)) > limit:
                sentences.pop()
            text = shorten(' '.join(sentences), limit, placeholder='…')
        reason = proposal.ask.strip() if proposal else ''
        value = None
        if biometric(field):
            reason = 'Review the biometric identity check and choose whether you consent.'
        elif re.search(r'clearance|ts/sci', field.label + ' ' + field.description, re.I) and not (
                (never and interview.get('clearance.held') is None or interview.get('clearance.held') == 'none')
                and text.lower() in ('no', 'none', 'never', 'no clearance', 'no active clearance')):
            reason = 'Confirm your security clearance answer.'
        elif (text and (not reason or narrative_question(field, job.get('company', '')))
              and compatible_answer(field.type, text) and valid_value(field, text)):
            value = remembered_choice(field, text)
        answers[field.id] = Answer(value=value, source='required draft', reason=reason or (
            'Check this suggested answer before applying.' if value else f'Please answer “{field.label}”.'))
    return answers
