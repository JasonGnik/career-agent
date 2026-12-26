"""Walk a multi-page application from DOM text, then stop on the review page."""
from datetime import date
from pathlib import Path

from .answer_rules import category, rule_answer
from .ats_drafting import Answer, Draft, draft_form
from .ats_schema import ApplicationForm, coverage
from .ats_skill import load as load_skill, propose as propose_skill
from .deck_answers import eligibility_country
from .generic_fields import extract_fields, submit_button
from .review_drafts import required_draft, review_draft

PAGE_LIMIT = 16


def page_text(fields) -> str:
    """Describe the visible controls as text. The model never receives a screenshot."""
    lines = []
    for field in fields:
        options = ', '.join(option.label for option in field.options)
        required = 'required' if field.required else 'optional'
        lines.append(f'{field.id}: {field.label} [{field.type}, {required}]'
                     + (f' options: {options}' if options else ''))
    return '\n'.join(lines)


def draft_page(form, profile, files, job, rows, today=None, model=None, interview=None):
    today = today or date.today()
    draft = draft_form(form, profile, {role: Path(path).name for role, path in files.items()}, job=job)
    answers = dict(draft.answers)
    country = eligibility_country(form, job)
    evidence = {'interview': interview or {}, 'rule_rows': rows, 'disclosures': profile.get('eeo', {})}
    for field in form.fields:
        answer = answers[field.id]
        if answer.value or field.file_upload or field.type in ('hidden', 'unsupported', 'file'):
            continue
        proposal = rule_answer(field, profile, job, rows, today, country=country, interview=interview)
        if not proposal and not field.survey:
            proposal = review_draft(field, profile, rows, today, category(field),
                                    company=job.get('company', ''))
        if not proposal and field.required:
            proposal = required_draft(field, profile, evidence)
        if proposal and proposal.value:
            answers[field.id] = proposal
    filled = {key for key, answer in answers.items() if answer.value}
    draft = Draft(answers=answers, **coverage(form.fields, filled))
    if model:
        from .generic_model import fill_missing
        draft = fill_missing(form, draft, profile, **model)
    return draft


def review_ready(frame) -> bool:
    button = submit_button(frame)
    if button and button.is_visible() and button.is_enabled():
        return True
    return bool(frame.evaluate(r"""() => {
        const text = el => ((el.getAttribute('aria-label') || el.innerText || el.value || '')
            .replace(/\s+/g, ' ').trim());
        const visible = el => el.checkVisibility({visibilityProperty: true}) && el.getClientRects().length;
        const finals = [...document.querySelectorAll('button, input[type=submit], [role=button]')]
            .filter(el => visible(el) && !el.disabled &&
                /^(?:submit(?: (?:my |your |job )?application)?|apply(?: now| for this (?:job|position))?|send application)$/i.test(text(el)));
        return finals.length === 1;
    }"""))


def advance(frame, labels=()) -> str:
    """Click one Next or Continue control. Never click Submit. Returns the clicked label."""
    if review_ready(frame):
        return ''
    clicked = frame.evaluate(r"""labels => {
        const text = el => ((el.getAttribute('aria-label') || el.innerText || el.value || '')
            .replace(/\s+/g, ' ').trim());
        const visible = el => el.checkVisibility({visibilityProperty: true}) && el.getClientRects().length;
        const buttons = [...document.querySelectorAll('button, input[type=button], input[type=submit], [role=button]')]
            .filter(el => visible(el) && !el.disabled);
        if (buttons.some(el => /^(?:submit(?: (?:my |your |job )?application)?|apply(?: now| for this (?:job|position))?|send application)$/i.test(text(el))))
            return '';
        const allowed = new Set(labels.map(label => label.toLowerCase()));
        const next = buttons.filter(el => {
            const label = text(el).replace(/\s*[→›»]$/, '');
            return (allowed.has(label.toLowerCase())
                || /^(?:next(?: step)?|continue|save and continue|save & continue)$/i.test(label))
                && !/submit|apply|send|finish|complete/i.test([el.id, el.name, el.value, el.getAttribute('aria-label'), el.title].join(' '));
        });
        if (next.length !== 1) return '';
        const label = text(next[0]).replace(/\s*[→›»]$/, '');
        const submitter = next[0].type === 'submit' && !next[0].getAttribute('onclick');
        if (submitter) window.__careerSubmitOnce = true;
        next[0].click();
        if (submitter) window.__careerSubmitOnce = false;
        return label;
    }""", list(labels))
    return clicked or ''


def _form(posting, frame, fields):
    title = frame.title() if hasattr(frame, 'title') else frame.page.title()
    return ApplicationForm(ats=posting.ats, board=posting.board, job_id=posting.job_id,
                           apply_url=frame.url.split('#')[0], source_url=frame.url,
                           title=title, fields=fields)


def _visible_invalid(frame):
    return frame.evaluate("""() => [...document.querySelectorAll('input,select,textarea')].some(el => {
        if (!el.willValidate || el.validity.valid) return false;
        return el.checkVisibility({visibilityProperty: true}) && el.getClientRects().length;
    })""")


def _missing(form, draft):
    return [field.label or field.id for field in form.fields
            if field.required and not draft.answers[field.id].value]


def card_id(index, field_id):
    return f'{index}:{field_id}'


def _expected(expected, index):
    if not expected:
        return None
    prefix = f'{index}:'
    named = [field for field in expected if field.id.startswith(prefix)]
    if named:
        return named
    if index == 0 and not any(':' in field.id for field in expected):
        return list(expected)
    return []


def _bindings(visible, complete):
    """Match an ordered subset without relying on positions that move as questions appear."""
    def identity(field):
        name = '' if field.name == field.id.split(':')[-1] else field.name
        return field.model_copy(update={'id': '', 'name': name})

    if len(visible) == len(complete):
        if all(identity(a) == identity(b) for a, b in zip(visible, complete, strict=True)):
            return {a.id: b.id for a, b in zip(visible, complete, strict=True)}
        return None
    targets = [identity(field) for field in complete]
    result = {}
    previous = -1
    for field in visible:
        key = identity(field)
        if targets.count(key) != 1 or (position := targets.index(key)) <= previous:
            return None
        result[field.id] = complete[position].id
        previous = position
    return result


def matches_answer(field, observed, answer):
    from .ats_filler import equivalent

    if field.type == 'boolean' and field.raw_type == 'checkbox':
        return isinstance(observed, list) and (len(observed), answer) in ((1, 'Yes'), (0, 'No'))
    return equivalent(field, observed, answer)


def walk(page, posting, profile, files, job, rows=(), *, today=None, model=None,
         approved=None, expected=None, collect=False, interview=None):
    """Fill each page and advance until review. Submission stays blocked."""
    from .ats_filler import fill_fields, readback

    skill = load_skill(posting.ats)
    pages, collected, proposals = [], [], {}
    proposal = None
    expanding = None

    def done(status, reason, text=''):
        if status == 'review' and _expected(expected, len(pages)):
            status, reason = 'needs_manual', 'The employer skipped a page of approved questions.'
        return dict(status=status, reason=reason, pages=pages, fields=collected,
                    proposals=proposals, submit_clicked=False, page_text=text, skill=skill['ats'],
                    skill_proposal=proposal)

    for _ in range(PAGE_LIMIT):
        index = len(pages)
        if page.locator('input[type=password]:visible, input[autocomplete=one-time-code]:visible').count():
            return done('needs_manual', 'The employer needs you to sign in or enter a code.')
        frame = page
        fields = extract_fields(frame)
        if not fields:
            for child in page.frames:
                if child != page.main_frame and (found := extract_fields(child)):
                    frame, fields = child, found
                    break
        known = {}
        if expanding:
            prior, answers = expanding
            mapping = _bindings(prior, fields)
            if not mapping or len(fields) <= len(prior):
                return done('needs_manual', 'The employer changed the form. Prepare this card again.')
            known = {new: answers[old] for old, new in mapping.items()}
            expanding = None
        text = page_text(fields)
        labels = [field.label for field in fields]
        if not fields:
            if review_ready(frame):
                return done('review', 'Reached the review page. Nothing was sent.', text)
            return done('needs_manual', 'No application questions appeared.', text)
        wanted = _expected(expected, index)
        bindings = _bindings(fields, wanted) if wanted is not None else {f.id: f.id for f in fields}
        if bindings is None:
            if index and not wanted:
                return done('needs_manual', 'The employer added questions. Review them before approving again.', text)
            return done('needs_manual', 'The employer changed the form. Prepare this card again.', text)
        if collect:
            if known:
                del collected[-len(known):]
            collected.extend(field.model_copy(update={'id': card_id(index, field.id)}) for field in fields)
        pending = [field for field in fields if field.id not in known]
        form = _form(posting, frame, pending)
        if approved is None:
            draft = draft_page(form, profile, files, job, rows, today, model, interview)
            if missing := _missing(form, draft):
                return dict(**done('needs_manual', 'No answer for ' + missing[0] + '.', text), draft=draft)
        else:
            answers = {}
            for field in pending:
                key = bindings[field.id].split(':')[-1]
                answer = approved.get(card_id(index, key), approved.get(key))
                if answer is None:
                    return done('needs_manual', 'The employer added questions. Review them before approving again.', text)
                answers[field.id] = Answer.model_validate(answer)
            draft = Draft(answers=answers, **coverage(pending, {k for k, a in answers.items() if a.value}))
        report = fill_fields(frame, form, draft, {role: Path(path) for role, path in files.items()})
        known.update(draft.answers)
        after = extract_fields(frame)
        if not report['failures'] and not report['missing_required'] and len(after) > len(fields):
            expanding = fields, known
            continue
        if after != fields or (wanted is not None and len(wanted) != len(fields)):
            return done('needs_manual', 'The employer changed the form. Open the posting to check the new questions.', text)
        complete = form.model_copy(update={'fields': fields})
        observed = readback(frame, complete)
        if collect:
            proposals.update({card_id(index, key): answer for key, answer in known.items()
                              if answer.source in ('model', 'model cache')})
        pages.append(dict(text=text, fields=labels, readback=observed, failures=report['failures'], answers=known))
        if report['failures']:
            return done('needs_manual', 'Could not fill ' + next(iter(report['failures'])) + '.', text)
        if report['missing_required']:
            missing_ids = {key for group in report['missing_required'] for key in group}
            label = next((field.label for field in fields if field.id in missing_ids), 'a required question')
            return done('needs_manual', 'Could not verify ' + label + '. Open the posting to check it.', text)
        values = {row['id']: row['raw_value'] for row in observed}
        for field in fields:
            value = known[field.id].value
            if value and not field.file_upload and not matches_answer(field, values.get(field.id), value):
                return done('needs_manual', f'Could not verify {field.label}. Open the posting to check it.', text)
        if _visible_invalid(frame):
            return done('needs_manual', 'The employer flagged an answer.', text)
        if review_ready(frame):
            return done('review', 'Reached the review page. Nothing was sent.', text)
        if not (label := advance(frame, skill['next'])):
            return done('needs_manual', 'No Next button and no review page.', text)
        if update := propose_skill(posting.ats, label):
            proposal = update
        page.wait_for_timeout(300)
        if review_ready(frame):
            after = extract_fields(frame)
            if after == fields and readback(frame, complete) != observed:
                return done('needs_manual', 'The employer changed an answer on review.', text)
            if not after or after == fields:
                return done('review', 'Reached the review page. Nothing was sent.', text)
    return done('needs_manual', 'The application has more pages than the walker allows.')
