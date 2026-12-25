"""Greenhouse survey policy and page-wide attachment checks."""
import re

from .application_judgment import normalize
from .ats_consent import pronouns_decline_text
from .ats_drafting import DECLINE_OPTIONS, required_hispanic_disclosure

_DECLINES = DECLINE_OPTIONS | {
    'undeclared', 'decline to state', 'not declared', 'i decline to self-identify',
    'i decline to self identify', 'decline to disclose', 'i prefer not to disclose',
    'i do not wish to disclose', 'i choose not to answer', "i don't wish to self-identify",
    'i do not wish to self identify', 'prefer not to self-identify',
}


def demographic_label(label: str) -> bool:
    return bool(re.search(
        r'\b(?:gender|hispanic|latino|veterans?|race|ethnicity|disability|self[- ](?:id|identification|identify))\b',
        normalize(label).replace('_', ' ')))


def check_disclosures(values: dict, answers: dict) -> None:
    approved = {normalize(k).rstrip('* '): normalize(v) for k, v in answers.items() if isinstance(v, str)}
    for label, value in values.items():
        if not value or not demographic_label(label):
            continue
        choice = normalize(str(value)).replace('’', "'").rstrip(' .')
        if choice not in _DECLINES and normalize(str(value)) != approved.get(normalize(label).rstrip('* ')):
            raise ValueError('Unapproved self-identification response on review.')


def survey(field):
    if field.file_upload or field.type == 'hidden':
        return False
    return field.survey or demographic_label(f'{field.name} {field.label}')


def survey_value(field, answer, *, allow_private_eeo=True):
    if answer.value:
        if answer.source == 'job_answer':
            return answer.value
        if allow_private_eeo and answer.source == 'review draft':
            return answer.value
        if answer.source == 'survey decline' and answer.value == pronouns_decline_text(field):
            return answer.value
        if (allow_private_eeo and answer.source == 'profile.eeo.hispanic_or_latino'
                and required_hispanic_disclosure(field)):
            return answer.value
    declines = [o.value for o in field.options if o.value and
                normalize(o.label).replace('’', "'").rstrip(' .') in _DECLINES]
    if len(declines) == 1 and sum(o.value == declines[0] for o in field.options) == 1:
        return declines if field.type == 'multi_select' else declines[0]
    return None


def attachment_slot(field, role):
    if not role:
        return False
    name = field.name.removesuffix('[]')
    if name in ('resume', 'cover_letter'):
        return name == role
    label = normalize(field.label)
    if re.search(r'cover[ _-]*letter', f'{name} {label}', re.I):
        return role == 'cover_letter'
    if re.search(r'\b(?:resume|résumé|cv)\b', label):
        return role == 'resume'
    return role not in ('resume', 'cover_letter')


def attachments_match(page, rows):
    # The last readback may project just the approved uploads. Account for every
    # occupied picker and visible receipt, including slots outside that projection.
    ids = [row['id'] for row in rows if row['sha256']]
    return page.evaluate(r"""ids => {
        const files = new Set([...document.querySelectorAll('input[type=file]')].filter(e=>e.files.length));
        const names = '.file-upload__filename,.filename,.file-name,[data-filename]';
        const candidates = document.querySelectorAll(names + ',.file-upload :is(span,a,div)');
        const chips = new Set([...candidates].filter(e=>{
            const text = e.innerText?.trim();
            return text && e.getClientRects().length && (e.matches(names) ||
                (!e.children.length && /\.(pdf|docx?|rtf|txt|odt)$/i.test(text)));
        }));
        let resumes = 0;
        for (const id of ids) {
            const s = window.__careerAttachments?.get(id);
            if (!s || s.changes !== 1 || !s.group.isConnected || s.error() || s.busy()) return false;
            if (s.role === 'resume' && ++resumes > 1) return false;
            const input = s.input;
            if (s.wrongSlot()) return false;
            const present = files.delete(input);
            if (present && (input.files.length !== 1 || input.files[0] !== s.file || !s.group.contains(input))) return false;
            const chip = s.chip();
            if (s.receipt && chip !== s.receipt) return false;
            if (!present && (input.isConnected || !s.receipt)) return false;
            if (chip) {
                if (s.previous || chip !== s.receipt) return false;
                for (const node of chips) {
                    if ((node.contains(chip) || chip.contains(node)) && node.innerText.trim() === s.name)
                        chips.delete(node);
                }
            }
        }
        return !files.size && !chips.size;
    }""", ids)


def hosted_surveys(page, form, draft):
    """Greenhouse can publish a race field but render an ethnicity selector first."""
    from .ats_drafting import Answer
    from .ats_schema import FormField, Option

    name = 'hispanic_ethnicity'
    if any(name in (f.name, f.id, f.control_id) for f in form.fields):
        return form, draft
    control = page.locator('input#hispanic_ethnicity[role=combobox]')
    if not control.count():
        return form, draft
    if control.count() != 1:
        raise ValueError('Ambiguous ethnicity control.')
    decline = 'Decline To Self Identify'
    field = FormField(id=name, name=name, label='Are you Hispanic/Latino?', type='single_select',
                      required=False, survey=True, raw_type='select',
                      options=[Option(value=decline, label=decline)])
    return (form.model_copy(update={'fields': [field, *form.fields]}),
            draft.model_copy(update={'answers': {**draft.answers, name: Answer()}}))
