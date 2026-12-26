"""Match Greenhouse's remote education choices at review and in the hosted widget."""
import json
import re
import unicodedata
from calendar import month_name
from time import monotonic

import httpx
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .ats_schema import Option


ASHBY_EDUCATION = '_systemfield_education_history'


def ashby_education_fields(fields):
    """Expose the first education entry's actual controls from Ashby's grouped schema."""
    if sum(field.name == ASHBY_EDUCATION for field in fields) != 1:
        return fields
    result = []
    months = [Option(value=str(month), label=month_name[month]) for month in range(1, 13)]
    for field in fields:
        if (field.name != ASHBY_EDUCATION or field.raw_type != 'EducationHistory' or field.type != 'unsupported'
                or not field.required or field.survey):
            result.append(field)
            continue
        for part, label, kind, options in (
            ('school', 'School', 'text', []),
            ('degree', 'Degree', 'text', []),
            ('major', 'Field of Study', 'text', []),
            ('startDate-month', 'Start month', 'single_select', months),
            ('startDate-year', 'Start year', 'number', []),
            ('endDate-month', 'End month', 'single_select', months),
            ('endDate-year', 'End year', 'number', []),
            ('isCurrent', 'Still a student?', 'boolean', []),
        ):
            result.append(field.model_copy(update={
                'id': field.id if part == 'school' else f'{field.id}-{part}',
                'name': f'{ASHBY_EDUCATION}-{part}', 'label': f'{field.label} — {label}', 'type': kind,
                'raw_type': f'EducationHistory.{part}', 'section': 'Education',
                'required': part == 'school', 'options': options,
            }))
    return result


def ashby_education_part(field):
    return field.raw_type.removeprefix('EducationHistory.') if field.raw_type.startswith('EducationHistory.') else ''


def select_ashby_school(page, control, value):
    school = value.strip()
    control.click(timeout=5000)
    control.fill(school, timeout=5000)
    deadline = monotonic() + 6
    while monotonic() < deadline:
        if menu := control.get_attribute('aria-controls'):
            options = page.locator('[id=' + json.dumps(menu) + ']').get_by_role('option')
            names = options.locator('[class*="canonicalSchoolResultName"]').all_text_contents()
            matches = [name for name in names if words(name) == words(school)]
            if len(matches) == 1:
                name = options.locator('[class*="canonicalSchoolResultName"]').get_by_text(matches[0], exact=True)
                if name.count() != 1 or name.evaluate("e=>e.closest('button')?.type==='submit'"):
                    raise ValueError('The school option cannot be selected safely.')
                name.click(timeout=5000)
                control.locator('xpath=self::*[@aria-expanded="false"]').wait_for(timeout=5000)
                if control.input_value() != matches[0]:
                    raise ValueError('The employer did not retain the school selection.')
                control.evaluate("""(e, name) => {
                    e.__careerSelectedSchool = name;
                    e.addEventListener('input', () => { e.__careerSelectedSchool = null; }, {once: true});
                }""", matches[0])
                return matches[0]
        page.wait_for_timeout(100)
    raise ValueError('No unique employer school option matched the approved school.')


def education_list(field):
    if field.section == 'Education' and field.raw_type == 'combobox':
        return {'school':'schools','discipline':'disciplines'}.get(field.id.partition('--')[0])
    return None


def words(value):
    value = re.sub(r'\s*\([A-Z]{2,6}\)\s*$', '', value.strip())
    label = ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', value).casefold()))
    return re.sub(r'\bpenn state(?: university)?\b', 'pennsylvania state university', label)


def main_label(value):
    label = value.partition(',')[0].strip()
    return re.sub(r"^(?:(?:bachelor|master)(?:[’']s)?(?: of [\w ]+?)?(?: degree)?|[bm]\.?[as]\.?) in\s+",
                  '', label, flags=re.I)


def search_terms(value):
    main = main_label(value)
    # The widget does substring searches, so trailing qualifications or campus punctuation can hide a match.
    tokens = re.findall(r'\w+', main)
    terms = [' '.join(tokens[:3]), main]
    if 'pennsylvania state university' in words(main):
        terms.extend(['Pennsylvania State University','Penn State'])
    elif len(tokens) >= 3:
        terms.append(' '.join(tokens[-2:]))
    return list(dict.fromkeys(t for t in [*terms,'Other'] if t))


def education_match(value, labels):
    unique = list(dict.fromkeys(labels))
    if value in unique:
        return value
    main = words(main_label(value))
    if not main:
        return None
    campus = words(value.partition('|')[0].partition(',')[2])
    if campus:
        campuses = {label: words(label).removeprefix(main + ' ') for label in unique
                    if words(label).startswith(main + ' ')}
        matches = [label for label, name in campuses.items()
                   if name == campus or ''.join(part[0] for part in name.split()) == campus]
        if matches:
            return matches[0] if len(matches) == 1 else None
    matches = [label for label in unique if words(label) == main]
    if matches:
        return matches[0] if len(matches) == 1 else None
    if campus and re.search(r'\b(?:university|college|institute|school)\b', main):
        return None
    requested = set(main.split())
    scores = {}
    for label in unique:
        offered = set(words(label).split())
        common = requested & offered
        if len(common) < 2 or not common - {'state','university','of','the','college','institute'}:
            continue
        score = len(common) / len(requested | offered)
        if score >= 2/3:
            scores[label] = score
    threshold = max(scores.values(), default=0)
    best = [label for label, score in scores.items() if score == threshold]
    return best[0] if len(best) == 1 else None


def prepare_education(posting, fields, answers, transport=None):
    """Read the same public option directory as the widget, only for supplied education answers."""
    if posting.ats != 'greenhouse':
        return
    host = posting.host.removeprefix('job-')
    with httpx.Client(transport=transport, timeout=6, follow_redirects=False) as client:
        for field in fields:
            catalog = education_list(field)
            answer = answers[field.id]
            if not catalog or not answer.value:
                continue
            label = None
            try:
                for term in search_terms(answer.value):
                    if catalog == 'schools' and term == 'Other':
                        continue
                    response = client.get(f'https://{host}/v1/boards/{posting.board}/education/{catalog}',
                                          params={'term':term,'page':1})
                    items = response.raise_for_status().json()['items']
                    labels = [item['text'] for item in items if isinstance(item,dict) and isinstance(item.get('text'), str)]
                    label = education_match(answer.value, labels)
                    if not label and term == 'Other' and 'Other' in labels:
                        label = 'Other'
                    if label:
                        break
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                label = None
            if catalog == 'schools' and label is None:
                answer.needs_review = True
                answer.reason = 'Confirm the school name. The directory did not return a unique match.'
                continue
            answer.value = label
            if label == 'Other':
                answer.needs_review = True
                answer.reason = 'Review Other. The employer did not list a unique match for the imported education.'
            elif label is None:
                answer.source = ''
                answer.needs_review = True
                answer.reason = 'Choose an employer education option. A matching label could not be verified.'


def open_dropdown(control):
    if not control.evaluate("e=>e.matches('input.select__input[role=combobox]')"):
        control.click(timeout=5000)
        return
    # React Select can render before its listeners are installed. Require an
    # actual response before typing, without waiting for stable mouse coordinates.
    for _ in range(10):
        if control.get_attribute('aria-expanded') == 'true':
            return
        control.press('ArrowDown', timeout=5000)
        try:
            control.locator('xpath=self::*[@aria-expanded="true"]').wait_for(state='attached', timeout=1000)
            return
        except PlaywrightTimeout:
            continue
    raise ValueError('Dropdown did not open.')


def activate_option(option):
    option.wait_for(state='visible', timeout=5000)
    action = option.evaluate("""e=>{
        if(e.type==='submit' || e.closest('button:not([type=button]),[aria-disabled=true],[inert]'))
            return 'blocked';
        if(!e.matches('div.select__option[role=option]') || !e.closest('[role=listbox]'))return 'pointer';
        if(e.closest('label,a[href]') || getComputedStyle(e).pointerEvents==='none' ||
                !e.checkVisibility({visibilityProperty:true,opacityProperty:true}))return 'blocked';
        e.click();
        return 'selected';
    }""")
    if action == 'blocked':
        raise ValueError('The dropdown option cannot be selected safely.')
    if action == 'pointer':
        option.click(timeout=5000)


def select_education(page, control, value):
    open_dropdown(control)
    for term in search_terms(value):
        if term == 'Other' and value != 'Other':
            continue
        control.fill(term, timeout=5000)
        deadline = monotonic() + 6
        while monotonic() < deadline:
            menu = control.get_attribute('aria-controls')
            if menu:
                options = page.get_by_role('listbox').and_(page.locator('[id=' + json.dumps(menu) + ']'))
                labels = options.get_by_role('option').all_text_contents()
                label = education_match(value, labels)
                if label:
                    item = options.get_by_role('option', name=label, exact=True)
                    if item.count() == 1:
                        activate_option(item)
                        return label
            page.wait_for_timeout(100)
    raise ValueError('No matching employer education option.')
