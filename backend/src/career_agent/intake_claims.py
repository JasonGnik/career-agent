"""Identity and input constraints for explicit, reviewable interview responses."""
import hashlib
import json
import re
from datetime import date

from .application_judgment import normalize


def answer_format(field):
    q = normalize(field.label).rstrip('?.: ')
    if field.type in ('single_select', 'boolean'):
        return 'choice'
    if field.type == 'date':
        return 'date'
    if re.fullmatch(r'(start|end|graduation) date (month|year)', q):
        return q.split()[-1]
    if re.fullmatch(r'(?:how many |total |number of )?years? (?:of |with |using |in ).*', q):
        return 'years'
    return 'number' if field.type == 'number' else 'text'


def valid_value(field, value):
    kind = answer_format(field)
    if kind == 'date':
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    if kind == 'month':
        return bool(re.fullmatch(r'0?[1-9]|1[0-2]', value))
    if kind == 'year':
        return bool(re.fullmatch(r'(19|20)[0-9]{2}', value))
    if kind in ('number', 'years'):
        return bool(re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]+)?', value)) and (
            kind != 'years' or float(value) <= 100)
    return bool(value.strip())


def history_slot(field):
    return re.fullmatch(r'(company-name|title|duties|responsibilities|start-date-month|start-date-year|'
                        r'end-date-month|end-date-year)-(\d+)', field.name)


def intake_key(field, job, response):
    """Refine existing reuse boundaries. Share exact employer history and policy across its openings."""
    if not response:
        return None
    q = normalize(field.label).rstrip('?.: ')
    company = normalize(job['company'])
    section = field.section
    scope = response
    if slot := history_slot(field):
        scope = ('employment', slot[0], q)
    elif re.fullmatch(r'(?:sat|act|gre) score|gpa \((?:undergraduate|graduate|doctorate)\)', q):
        scope = ('education', q)
    elif re.fullmatch(r'do you know anyone currently at [\w .&-]+', q):
        scope = ('acquaintance', q)
    elif company and (q == 'ai policy for application' or (
            company in q and re.search(r'\b(interviewed|worked|employed|consulted|employment history|know anyone)\b', q)
            and not re.search(r'\b(this role|this position|job|location|team|office)\b', q))):
        scope = (company, field.label)
    elif section in ('Employment', 'Education', 'Experience'):
        scope = (response, job.get('url'), field.id)
    elif re.fullmatch(r'(?:start|end) date (?:month|year)|title|company name|employer|'
                      r'additional information|please specify|description|duties|responsibilities', q):
        scope = (job.get('url'), field.id, q)
    elif re.search(r'\b(?:this (?:job|role|position)|the role|the position|here|above|below|'
                   r'this location|your area|this office|these requirements|this opportunity)\b', q):
        scope = (job.get('url'), field.id, q)
    elif re.search(r'\b(?:our|us at|policy|attest|certify|confirm)\b', q):
        scope = (company, field.label)
    identity = [scope, section, field.description, answer_format(field),
                sorted(normalize(o.label) for o in field.options if o.value) if field.options else
                ['no', 'yes'] if field.type == 'boolean' else []]
    return 'application.response.intake-' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
