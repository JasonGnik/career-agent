"""Walk a multi-page application from DOM text, then stop on the review page."""
from datetime import date
from pathlib import Path

from .answer_rules import category, rule_answer
from .ats_drafting import Draft, draft_form
from .ats_schema import ApplicationForm, coverage
from .ats_skill import load as load_skill, propose as propose_skill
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


def draft_page(form, profile, files, job, rows, today=None, model=None):
    today = today or date.today()
    draft = draft_form(form, profile, {role: Path(path).name for role, path in files.items()}, job=job)
    answers = dict(draft.answers)
    evidence = {'interview': {}, 'rule_rows': rows, 'disclosures': profile.get('eeo', {})}
    for field in form.fields:
        answer = answers[field.id]
        if answer.value or field.file_upload or field.type in ('hidden', 'unsupported', 'file'):
            continue
        proposal = rule_answer(field, profile, job, rows, today)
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
        next[0].click();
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


def walk(page, posting, profile, files, job, rows=(), *, today=None, model=None):
    """Fill each page and advance until review. Submission stays blocked."""
    from .ats_filler import fill_fields, readback

    skill = load_skill(posting.ats)
    pages = []
    proposal = None
    for _ in range(PAGE_LIMIT):
        if page.locator('input[type=password]:visible, input[autocomplete=one-time-code]:visible').count():
            return dict(status='needs_manual', reason='The employer needs you to sign in or enter a code.',
                        pages=pages, submit_clicked=False, page_text='', skill=skill['ats'])
        frame = page
        fields = extract_fields(frame)
        if not fields:
            for child in page.frames:
                if child != page.main_frame and (found := extract_fields(child)):
                    frame, fields = child, found
                    break
        text = page_text(fields)
        if review_ready(frame) and not fields:
            return dict(status='review', reason='Reached the review page. Nothing was sent.',
                        pages=pages, submit_clicked=False, page_text=text, skill=skill['ats'],
                        skill_proposal=proposal)
        if not fields:
            return dict(status='needs_manual', reason='No application questions appeared.',
                        pages=pages, submit_clicked=False, page_text=text)
        form = _form(posting, frame, fields)
        draft = draft_page(form, profile, files, job, rows, today, model)
        if missing := _missing(form, draft):
            return dict(status='needs_manual', reason='No answer for ' + missing[0] + '.',
                        pages=pages, submit_clicked=False, page_text=text, draft=draft)
        report = fill_fields(frame, form, draft, {role: Path(path) for role, path in files.items()})
        observed = readback(frame, form)
        pages.append(dict(text=text, fields=[field.label for field in fields],
                          readback=observed, failures=report['failures']))
        if report['failures'] or report['missing_required']:
            label = next(iter(report['failures']), None) or 'a required question'
            return dict(status='needs_manual', reason='Could not fill ' + str(label) + '.',
                        pages=pages, submit_clicked=False, page_text=text)
        if _visible_invalid(frame):
            return dict(status='needs_manual', reason='The employer flagged an answer.',
                        pages=pages, submit_clicked=False, page_text=text)
        if review_ready(frame):
            return dict(status='review', reason='Reached the review page. Nothing was sent.',
                        pages=pages, submit_clicked=False, page_text=text, skill=skill['ats'],
                        skill_proposal=proposal)
        if not (label := advance(frame, skill['next'])):
            return dict(status='needs_manual', reason='No Next button and no review page.',
                        pages=pages, submit_clicked=False, page_text=text, skill=skill['ats'])
        if update := propose_skill(posting.ats, label):
            proposal = update
        page.wait_for_timeout(300)
        if review_ready(frame) and not extract_fields(frame):
            return dict(status='review', reason='Reached the review page. Nothing was sent.',
                        pages=pages, submit_clicked=False, page_text=text, skill=skill['ats'],
                        skill_proposal=proposal)
    return dict(status='needs_manual', reason='The application has more pages than the walker allows.',
                pages=pages, submit_clicked=False, page_text='', skill=skill['ats'])
