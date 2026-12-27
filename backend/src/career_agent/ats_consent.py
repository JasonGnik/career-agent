"""Distinguish a reported existing obligation from a new decision on an employer's form."""
import html
import re

from .application_judgment import eligibility_question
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
    r'(?P<impact>(?:an |any )?agreements? with a (?:current|former) employer(?:/third party)? '
    r'\(such as a non (?:solicitation or non )?compete agreement\) '
    r'that (?:may|could|would) (?:potentially )?limit your ability to perform the duties of '
    r'(?:this|the) (?:role|position)(?: you are applying for)?)'
    r'|'
    r'(?:(?:a|any) )?agreements? with a current or former employer that include '
    r'(?P<kinds_alt>non ?compet(?:e|ition)(?: (?:or|and/or) non ?solicitation)?)(?: provisions)?'
    r')'
    r'(?:[?.:].*)?'
)
_SIGNED_RESTRICTION = re.compile(
    r'have you signed any non ?competition or non ?solicitation agreement with any other employer '
    r'that might restrict you from working for this company'
    r'(?: \(you may be required to furnish a copy of the agreement\))?\? if yes,? please explain')
_PERSONAL_DECISION = re.compile(
    r'\b(?:attest(?:s|ation|ations)?|acknowledg(?:e|es|ement|ment|ements|ments|ing)|'
    r'consent(?:s|ed|ing)?|agree(?:s|d|ing)?|opt ?(?:in|out)|subscrib(?:e|ing)|'
    r'certify|arbitration|signature|terms (?:and conditions|of (?:service|use))|'
    r'(?:applicant|application|candidate) (?:declaration|certification)|'
    r'by (?:submitting|signing|checking|selecting (?:this (?:box|option)|i agree))|(?:i|you) (?:hereby )?'
    r'(?:accept|affirm|confirm|understand|declare|authorize|authorise)|'
    r'(?:may|can) we (?:contact|email|text|send)|'
    r'(?:email|text|contact) me (?:about|with) (?:future )?(?:job|career) (?:openings|opportunities|alerts)|'
    r'(?:like|wish|want|willing) to receive|(?:grant|give) (?:us |your )?permission|'
    r'permission to (?:contact|email|text)|sign (?:this|the|our|an?) (?:form|agreement|waiver)|'
    r'(?:true|complete|accurate) and (?:accurate|complete|correct)|'
    r'(?:sms|text|email|whatsapp) (?:notifications|updates|alerts))\b'
)
_BIOMETRIC = re.compile(
    r'\b(?:bio ?metric\w*|fac(?:e|ial) (?:scan|recognition|verification)|fingerprint(?:s|ing)?|voiceprints?|'
    r'selfie (?:based )?(?:identity )?(?:verification|check|to verify)|'
    r'verify (?:your|my) identity (?:using|with) (?:a )?selfie)\b'
)


def _biometric(text: str) -> bool:
    for match in _BIOMETRIC.finditer(text):
        if not re.search(r'\b(?:built|implemented|worked on|experience (?:implementing|with)) '
                         r'(?:an? )?(?:browser )?$', text[:match.start()]):
            return True
    return False


def biometric(field: FormField) -> bool:
    return _biometric(_field_text(field) + ' ' + _plain(field.name + ' ' + field.id))


def human_only(field: FormField) -> bool:
    """Check the entire control before consulting any saved answer or model."""
    label = _plain(field.label)
    details = [_plain(part) for part in (field.section, field.description, field.name, field.id)]
    details.extend(_plain(option.label) for option in field.options)
    if re.fullmatch(r'(?:for .+ to anticipate possible immigration timelines and obligations, )?'
                    r'could you confirm you are currently authorized to work in the country to which you are applying', label):
        label = label.replace('you confirm', '')
    if any(_PERSONAL_DECISION.search(part) for part in [label, *details]):
        return True
    # The factual non-compete question asks about an existing contract. A separate
    # agreement in the instructions or options still needs a fresh human decision.
    if _RESTRICTION.fullmatch(label) or _SIGNED_RESTRICTION.fullmatch(label.rstrip('.')):
        details = [re.sub(r'\bnon ?(?:compete|solicitation) agreements?\b', '', part) for part in details]
    else:
        details.append(label)
        if re.search(r'\bprivacy (?:policy|notice)\b', label):
            return True
    return any(re.search(r'\bagreements?\b', part) for part in details)


def restrictive_agreement_answer(label: str, has_agreement: bool | None, employer: str) -> str | None:
    """Knowing an agreement exists does not establish its effect at a specific employer."""
    q = _plain(label).rstrip('.')
    if _SIGNED_RESTRICTION.fullmatch(q):
        return 'No' if has_agreement is False else None
    question = _RESTRICTION.fullmatch(_plain(label))
    if not question or type(has_agreement) is not bool:
        return None
    kinds = question['kinds'] or question['kinds_alt'] or ''
    if question['impact']:
        return None if has_agreement else 'No'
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


def _field_text(field: FormField) -> str:
    parts = [field.label, field.section, field.description]
    parts.extend(option.label for option in field.options)
    return ' '.join(_plain(part) for part in parts if part)


_MARKETING_OR_LEGAL_EXTRA = re.compile(
    r'\b(?:arbitration|background check|drug (?:test|screen)|e-?sign|signature|'
    r'opt[- ]?(?:in|out)|(?:job|recruiting) alerts?|marketing|(?:sms|text) messages?|'
    r'(?:future|other) (?:job |employment |career )?opportunities|'
    r'newsletters?|(?:call|contact|email|text) (?:you|me) about)\b'
)

# Attest that the application is true/complete, or "I have read and agree to the terms listed above."
_CERTIFICATION = re.compile(
    r'(?:i (?:have )?(?:read and )?agree to the terms(?: and conditions)?(?: listed above)?'
    r'|i (?:hereby )?(?:certify|affirm|attest)(?: that)?'
    r'|(?:the )?(?:information|application) (?:provided |i have supplied )?is (?:true|accurate|complete)'
    r'|true and (?:complete|accurate|correct)'
    r'|(?:applicant|application|candidate) (?:declaration|certification))'
)

# Data-processing / privacy / terms-and-conditions consents, including "I consent to the above terms and conditions."
_DATA_PROCESSING = re.compile(
    r'(?:i consent to the (?:above )?terms and conditions'
    r'|consent to the above terms'
    r'|terms and conditions'
    r'|purpose of the data collection'
    r'|(?:data|personal data) (?:collection|processing|transfer)'
    r'|i accept (?:the |our )?(?:disclosure )?terms)'
)


def hispanic_or_latino_question(label: str) -> bool:
    q = re.sub(r'[^a-z]+', ' ', (label or '').casefold()).strip()
    return bool(re.fullmatch(
        r'(?:are you )?hispanic(?: or | and |/? )latino(?: or hispanic)?',
        q))


def pronouns_decline_text(field: FormField) -> str | None:
    if (field.required and field.type in ('text', 'textarea') and not field.options
            and _plain(field.label) in ('pronouns', 'preferred pronouns') and not human_only(field)
            and re.search(r'\bif you prefer not to answer(?: or wish to self identify privately)?[,]? '
                          r'(?:please )?(?:enter|put|type) [“"\x27]?n/a(?=[”"\x27).:;, ]|$)',
                          _plain(field.description))):
        return 'n/a'
    return None


def accept_authorized_acknowledgement(field: FormField) -> str | None:
    """Kind of box that may be checked only during an Accept-initiated fill.

    Returns 'certification', 'data_processing', or 'privacy'. Excludes marketing
    opt-ins, arbitration, background checks, and signatures.
    """
    if not field.required or eligibility_question(field) or field.type not in ('boolean', 'single_select', 'multi_select'):
        return None
    if field.type == 'multi_select' and len(field.options) != 1:
        return None
    text = _field_text(field)
    if _MARKETING_OR_LEGAL_EXTRA.search(text) or re.search(r'\bpersonally completed\b', text):
        return None
    option = _plain(field.options[0].label) if len(field.options) == 1 else ''
    if ((_plain(field.label) in ('point of data transfer', 'california consumer privacy act (ccpa)',
                                 'job applicant data privacy notice') and option == 'acknowledge')
            or option.startswith('i have read and acknowledge ') and 'privacy policy' in option):
        return 'privacy'
    if field.type == 'multi_select':
        return None
    if privacy_read_acknowledgement(field):
        return 'privacy'
    # Certification phrases take precedence over a generic "terms" mention.
    if _CERTIFICATION.search(text):
        return 'certification'
    if _DATA_PROCESSING.search(text):
        return 'data_processing'
    return None


def acknowledgement_yes(field: FormField) -> str | list[str] | None:
    """The control's Yes/checked value, if this is an Accept-authorized acknowledgement."""
    if not accept_authorized_acknowledgement(field):
        return None
    if field.type == 'boolean' or not field.options:
        return 'Yes'
    labels = {re.sub(r'[^a-z]+', ' ', (o.label or '').casefold()).strip(): o.value for o in field.options if o.value}
    for key in ('yes', 'i agree', 'i accept', 'i consent', 'agree', 'accept', 'acknowledge'):
        if key in labels:
            return [labels[key]] if field.type == 'multi_select' else labels[key]
    if len(labels) == 1 and any(label.startswith('i have read and acknowledge ') for label in labels):
        choice = next(iter(labels.values()))
        return [choice] if field.type == 'multi_select' else choice
    return None


def policy_read_confirmation(field: FormField) -> str | list[str] | None:
    """Find the affirmative choice for a read-only policy acknowledgement."""
    if field.survey or field.type not in ('boolean', 'single_select', 'multi_select'):
        return None
    if eligibility_question(field):
        label = re.sub(
            r'\b(?:we (?:will )?(?:consider requests for|offer|provide)|'
            r'(?:we )?(?:will )?work with employees to explore) (?:reasonable )?accommodations?\b',
            '', field.label, flags=re.I)
        if label == field.label or eligibility_question(field.model_copy(update={'label': label})):
            return None
    text = _field_text(field)
    if not re.search(r'\b(?:polic(?:y|ies)|guidelines?|privacy (?:notice|acknowledgement|disclosure|statement))\b', text):
        return None
    if (_CERTIFICATION.search(text) or _MARKETING_OR_LEGAL_EXTRA.search(text)
            or re.search(r'\b(?:citizen\w*|eligib\w*|sponsor\w*|visa\w*|residen\w*|non ?compet\w*|'
                         r'are you|(?:can|will|would|could|must) you(?! (?:confirm|acknowledge)\b)|'
                         r'i (?:am|will|can)|you (?:are|will|must)|'
                         r'and (?:have|do) you|and (?:provide|submit|disclose)|contract\w*|proof)\b', text)
            or re.search(r'\b(?:agre\w*|accept\w*|consent\w*|authori[zs]\w*|certif\w*|affirm\w*|attest\w*|'
                         r'comply|terms|waiv\w*|permit|pledge|promise|recording|not|never|haven.t|don.t|'
                         r'shar(?:e|ing)|sell|opt out|contact (?:me|you)|sign|subscribe|transfer(?:red)?|'
                         r'collect (?:my|your)|allow|grant|under penalty|will (?:follow|abide)|abide by|ever|violat\w*)\b', text)):
        return None
    if not re.search(r'\b(?:read|reviewed|understood|understand(?:ing)?|acknowledg(?:e|ed|ement|ment))\b', text):
        return None
    if field.type == 'boolean' and not field.options:
        return 'Yes'
    affirmative = [o.value for o in field.options if o.value and re.fullmatch(
        r'(?:yes|(?:i )?(?:acknowledge(?:/confirm)?|confirm)|(?:yes,? )?i (?:have (?:read|reviewed)|acknowledge receipt of) .+)',
        _plain(o.label).rstrip('.'))]
    if len(affirmative) == 1:
        if field.type == 'boolean':
            return 'Yes'
        return affirmative if field.type == 'multi_select' else affirmative[0]
    return None


JOB_CHOICE = 'Explicit answer for this job.'


def personal_choice(field: FormField) -> bool:
    """Approval of the rest of a card cannot authorize these controls."""
    if field.type in ('hidden', 'file', 'unsupported'):
        return False
    if not field.required and 'consent[marketing]' in (field.name, field.id):
        return True
    text = _field_text(field) + ' ' + _plain(field.name + ' ' + field.id)
    return bool(_biometric(text) or _CERTIFICATION.search(text) or re.search(
        r'\b(?:background (?:checks?|investigations?|screening)|criminal (?:record|history) checks?|'
        r'consumer reports?|drug (?:test|screen)\w*|arbitration|under penalty|'
        r'legal declaration|(?:i|you) (?:hereby )?(?:declare|attest|certify|affirm)|'
        r'(?:electronic|digital|applicant) signature|by (?:submitting|signing) (?:this|the) (?:application|form))\b',
        text))


def explicit_choice(answer):
    return answer.get('source') == 'job_answer' and answer.get('reason') == JOB_CHOICE and bool(answer.get('value'))
