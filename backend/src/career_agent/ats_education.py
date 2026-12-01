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
    suffix = words(value.partition(',')[2])
    campus = 'university park' if suffix in ('up','university park') else ''
    for exact in ([main + ' ' + campus,main] if campus else [main]):
        matches = [label for label in unique if words(label) == exact]
        if matches:
            return matches[0] if len(matches) == 1 else None
    requested = set(main.split())
    scores = {}
    for label in unique:
        offered = set(words(label).split())
        # An explicitly named campus may map to the university itself, but never a different campus.
        if campus and not offered <= requested and not set(campus.split()) <= offered:
            continue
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
