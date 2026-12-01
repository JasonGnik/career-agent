"""Match Greenhouse's remote education choices at review and in the hosted widget."""
import json
import re
import unicodedata
from time import monotonic

import httpx
from playwright.sync_api import TimeoutError as PlaywrightTimeout


def education_list(field):
    if field.section == 'Education' and field.raw_type == 'combobox':
        return {'school':'schools','discipline':'disciplines'}.get(field.id.partition('--')[0])
    return None


def words(value):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', value).casefold()))


def search_terms(value):
    main = value.partition(',')[0].strip()
    # The widget does substring searches, so trailing qualifications or campus punctuation can hide a match.
    short = ' '.join(re.findall(r'\w+', main)[:3])
    return list(dict.fromkeys(t for t in (short, main, 'Other') if t))


def education_match(value, labels):
    unique = list(dict.fromkeys(labels))
    if value in unique:
        return value
    full, main = words(value), words(value.partition(',')[0])
    if not main:
        return None
    for predicate in (lambda label: label == full, lambda label: label == main,
                      lambda label: label.startswith(main + ' '), lambda label: ' '+main+' ' in ' '+label+' '):
        matches = [label for label in unique if predicate(words(label))]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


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
            answer.value = label
            if label == 'Other':
                answer.needs_review = True
                answer.reason = 'Review Other. The employer did not list a unique match for the imported education.'
            elif label is None:
                answer.source = ''
                answer.needs_review = True
                answer.reason = 'Choose an employer education option. A matching label could not be verified.'


def select_education(page, control, value):
    # Server-rendered inputs can be visible before the React click handler is attached.
    for _ in range(2):
        if control.get_attribute('aria-expanded') == 'true':
            break
        control.click(timeout=5000)
        try:
            control.locator('xpath=self::*[@aria-expanded="true"]').wait_for(timeout=1500)
        except PlaywrightTimeout:
            continue
    for term in search_terms(value):
        control.fill(term, timeout=5000)
        deadline = monotonic() + 6
        while monotonic() < deadline:
            menu = control.get_attribute('aria-controls')
            if menu:
                options = page.get_by_role('listbox').and_(page.locator('[id=' + json.dumps(menu) + ']'))
                labels = options.get_by_role('option').all_text_contents()
                label = education_match(value, labels)
                if not label and term == 'Other' and 'Other' in labels:
                    label = 'Other'
                if label:
                    item = options.get_by_role('option', name=label, exact=True)
                    if item.count() == 1 and not item.evaluate("e=>e.type==='submit'"):
                        item.click(timeout=5000)
                        return label
            page.wait_for_timeout(100)
    raise ValueError('No matching employer education option.')
