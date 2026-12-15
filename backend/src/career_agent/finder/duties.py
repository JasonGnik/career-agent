"""Conservative evidence for duties explicitly requested by the candidate."""
import re

from .criteria import JobRecord


_COUNT = r'(?:[1-9]\d*|one|two|three|four|five|six|seven|eight|nine|ten)'
_TEAM = (
    r'(?:(?:a|the|your|our) )?(?:team|personnel|'
    rf'(?:{_COUNT} )?(?:staff|employees|people|team members|associates|workers|managers))'
)
_OBJECT_END = r'(?=$|[.,;:!?\n]| (?:and|or|in|at|of|with|to|across|on|for|while|but|who|including)\b)'
_TARGET = (
    r'(?:(?:a|an|the|your|our) )?(?:(?:annual|monthly|quarterly|personal|individual|team) ){0,2}'
    r'(?:\$[\d,.]+[mk]? )?(?:(?:sales|revenue|bookings|arr) (?:targets?|goals?|quotas?)|quotas?)'
)
_OPS = r'(?:(?:the|our) )?(?:daily|day to day) (?:\w+ ){0,2}operations'
_OWNER = r'(?:owns?|responsible for|accountable for|ownership of)'
_NEG = r"(?:not|never|won't|doesn't|don't) (?:be |have to |directly )?"


def _rule(label: str, positive: str, negative: str):
    return label, re.compile(rf'\b(?:(?P<conflict>{negative})|{positive})\b')


_RULES = {
    'direct_reports': _rule(
        'Direct reports',
        rf'(?:manages?|supervises?) {_TEAM}{_OBJECT_END}|{_COUNT}\+? direct reports?|'
        r'(?:have|has|with|manage|your) direct reports?|report(?:s)? directly to you|'
        r'direct reports? *: *[1-9]\d*',
        r'(?:no|without|zero|0) (?:any )?(?:direct reports?|people management|supervisory duties)|'
        r'direct reports? *: *(?:none|no|0)|individual contributor (?:role |position )?'
        rf'(?:without (?:a )?team|with no team){_OBJECT_END}|{_NEG}(?:have (?:any )?direct reports?|'
        rf'(?:manage|supervise) {_TEAM}{_OBJECT_END})',
    ),
    'revenue_target': _rule(
        'Revenue target',
        rf'(?:{_OWNER}|carry|carries|meet|achieve|hit|exceed) {_TARGET}|quota carrying',
        rf'(?:no|without) (?:ownership of |responsibility for )?{_TARGET}|'
        rf'{_NEG}(?:(?:{_OWNER}|carry|have|meet) {_TARGET}|'
        r'quota carrying)|non quota carrying',
    ),
    'daily_operations': _rule(
        'Daily operations',
        rf'(?:{_OWNER}|manages?|oversees?|runs?|leads?|directs?|supervises?) {_OPS}',
        rf'{_NEG}(?:{_OWNER}|manage|oversee|run|lead|direct|supervise) '
        rf'(?:{_OPS}|(?:the )?operations){_OBJECT_END}|'
        rf'(?:no|without) (?:responsibility for |ownership of ){_OPS}|'
        rf'no {_OPS}{_OBJECT_END}|no operational responsibilities',
    ),
}

_UNCERTAIN = re.compile(
    r"\b(?:may|might|could|potentially|experience|previously|ability|opportunity|"
    r"help|assist|support|your manager|your supervisor|our client|prior|"
    r"not|no|without|never|\w+n't)\b[^,;.!?\n]{0,65}$"
)


_QUALIFIER = re.compile(
    r' (?:team|department|background|experience|required|necessary|preferred|initially|yet|'
    r'at present|training|to start|at first|for now|(?:is|are) required|'
    r'strategy|software|limits?|caps?)\b'
)


def duties(job: JobRecord, required: list[str]) -> list[tuple[bool | None, str]]:
    """Keep missing, qualified or contradictory evidence open for review."""
    if not required:
        return []
    text = f'{job.title}\n{job.description}'.lower().replace('’', "'")
    text = re.sub(r'[^\S\n]+|[-‐‑–—]', ' ', text)
    results = []
    for key in required:
        if key not in _RULES:
            results.append((None, 'Unrecognized duty.'))
            continue
        label, pattern = _RULES[key]
        evidence = set()
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 80):match.start()]
            suffix = text[match.end():match.end() + 50]
            prefix = re.split(r'\b(?:but|however|yet|whereas|although)\b', prefix)[-1]
            if match['conflict'] and prefix.endswith(' and '):
                prefix = ''
            if _UNCERTAIN.search(prefix) or _QUALIFIER.match(suffix):
                continue
            evidence.add(match['conflict'] is None)
        if len(evidence) == 1:
            found = evidence.pop()
            results.append((found, f'{label} explicitly {"included" if found else "excluded"}.'))
        elif evidence:
            results.append((None, f'Conflicting evidence for {label.lower()}.'))
        else:
            results.append((None, f'{label} unclear.'))
    return results
