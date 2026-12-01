"""Distinguish a reported existing obligation from a new decision on an employer's form."""
import html
import re

from .ats_schema import FormField


def _plain(text: str) -> str:
    """ATS notices may split an acknowledgement across HTML spans."""
    text = html.unescape(re.sub(r'<[^>]+>', ' ', text))
    text = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', text)
    return ' '.join(re.sub(r'[_‐‑–—-]', ' ', text).casefold().split()).rstrip(' ?*:')


_RESTRICTION = re.compile(
    r'(?:are you (?:currently )?(?:subject to|bound by)|do you (?:currently )?have) '
    r'(?:'
    r'(?:(?:a|any) )?(?P<kinds>non ?compet(?:e|ition)(?: (?:or|and/or) non ?solicitation)?|non ?solicitation) '
    r'agreements?(?: that would (?:impact your ability to work at|'
    r'limit or restrict your ability to work (?:for|at)) (?P<employer>.+?)'
    r'(?: or prevent you from accepting a job offer from (?P=employer))?)?'
    r'|'
    r'(?:(?:a|any) )?agreements? with a current or former employer that include '
    r'(?P<kinds_alt>non ?compet(?:e|ition)(?: (?:or|and/or) non ?solicitation)?)(?: provisions)?'
    r')'
    r'(?:[?.:].*)?'
)
_PERSONAL_DECISION = re.compile(
    r'\b(?:attest(?:s|ation|ations)?|acknowledg(?:e|es|ement|ment|ements|ments|ing)|'
    r'consent(?:s|ed|ing)?|agree(?:s|d|ing)?|opt ?(?:in|out)|subscrib(?:e|ing)|'
    r'certify|arbitration|signature|terms (?:and conditions|of (?:service|use))|'
    r'(?:applicant|application|candidate) (?:declaration|certification)|'
    r'by (?:submitting|signing|checking|selecting)|(?:i|you) (?:hereby )?'
    r'(?:accept|affirm|confirm|understand|declare|authorize|authorise)|'
    r'(?:may|can) we (?:contact|email|text|send)|'
    r'(?:like|wish|want|willing) to receive|(?:grant|give) (?:us |your )?permission|'
    r'permission to (?:contact|email|text)|sign (?:this|the|our|an?) (?:form|agreement|waiver)|'
    r'(?:true|complete|accurate) and (?:accurate|complete|correct)|'
    r'(?:sms|text|email|whatsapp) (?:notifications|updates|alerts))\b'
)


def human_only(field: FormField) -> bool:
    """Check the entire control before consulting any saved answer or model."""
    label = _plain(field.label)
    details = [_plain(part) for part in (field.section, field.description, field.name, field.id)]
    details.extend(_plain(option.label) for option in field.options)
    if any(_PERSONAL_DECISION.search(part) for part in [label, *details]):
        return True
    # The factual non-compete question asks about an existing contract. A separate
    # agreement in the instructions or options still needs a fresh human decision.
    if _RESTRICTION.fullmatch(label):
        details = [re.sub(r'\bnon ?(?:compete|solicitation) agreements?\b', '', part) for part in details]
    else:
        details.append(label)
        if re.search(r'\bprivacy (?:policy|notice)\b', label):
            return True
    return any(re.search(r'\bagreements?\b', part) for part in details)


def restrictive_agreement_answer(label: str, has_agreement: bool | None, employer: str) -> str | None:
    """Knowing an agreement exists does not establish its effect at a specific employer."""
    question = _RESTRICTION.fullmatch(_plain(label))
    if not question or type(has_agreement) is not bool:
        return None
    kinds = question['kinds'] or question['kinds_alt'] or ''
    if question['employer']:
        if question['employer'] != _plain(employer):
            return None
        return None if has_agreement else 'No'
    if has_agreement and ' or ' not in kinds and ' and/or ' not in kinds:
        return None  # The interview covers either agreement without distinguishing the type.
    return 'Yes' if has_agreement else 'No'


def privacy_read_acknowledgement(field: FormField) -> bool:
    """True only for 'I have read and understand the privacy policy' boxes.

    Never matches a control that also certifies or submits the application.
    """
    label = _plain(field.label)
    if re.search(r'\b(?:submit(?:ting)?(?: this)?(?: application| form)?|certify|certification|'
                 r'true and (?:complete|accurate)|signature|e-?sign|under penalty|'
                 r'background check|drug (?:test|screen)|arbitration|'
                 r'terms (?:and conditions|of (?:service|use)))\b', label):
        return False
    return bool(re.search(
        r'(?:\bread\b|\breview(?:ed)?\b|\bunderstand(?:s|ing)?\b).{0,100}\bprivacy (?:policy|notice|statement)\b'
        r'|\bprivacy (?:policy|notice|statement)\b.{0,100}(?:\bread\b|\breview(?:ed)?\b|\bunderstand(?:s|ing)?\b)',
        label))
