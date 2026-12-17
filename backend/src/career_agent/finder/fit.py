"""Local evidence coverage for Finder and Review."""
import hashlib
import json
import re
from dataclasses import dataclass

from .dossier import _SKILL, _PREFERRED
from .profile import profile_summary
from .snapshot import short_excerpt, tidy

HEADINGS = {
    'preferred': r'your differentiators|desired skills|(?:strongly |additional )?preferred(?: skills| qualifications| requirements| experience)?|bonus|nice[- ]to[- ]haves?|extra (?:points|credit)|desirable|brownie points',
    'required': r'(?:minimum |basic |key |job |required )?(?:requirements?|qualifications?|skills|competencies)|'
                r'required|must[- ]haves?|what (?:you|we).{0,12}(?:bring|need|looking for)|who you are|about you|'
                r'what sets you apart|what you have|what you offer|your (?:background|experience|skills|qualifications)|you might (?:be|thrive)',
    'duties': r'(?:key |your |core |primary |job )?(?:responsibilities|duties)|what you.{0,8}(?:do|be doing|own)|'
              r'(?:about )?the (?:role|opportunity|position)|your (?:impact|mission|role)|role (?:summary|overview)',
    'skip': r'logistics|equal opportunity|our offer|about (?:the company|us)|technologies we use|perks|benefits|compensation|salary|about us|who we are|our (?:company|values|benefits)|why join|what we offer',
}
HEADER = re.compile('|'.join(f'(?P<{k}>{v})' for k, v in HEADINGS.items()), re.I)
NOISE = re.compile(
    r'\b(?:on behalf|partner company|our client|jobgether|equal (?:employment|opportunity)|eeo|discriminat\w*|'
    r'unsolicited|third.party (?:recruiters|agencies)|require travel|recruiting agencies|protected (?:class|status)|reasonable accommodation|applicants?|employment decisions|race,|sexual orientation|'
    r'pay offered|base pay|selected candidate|benefit package|privacy policy|salary|benefits|compensation|pay range|apply now|recruitment|we (?:are|were) (?:a|an|the)|'
    r'will review your information|our mission|world.s leading|founded in|join (?:our|us)|looking for|years? of experience|eligible for)\b|https?://', re.I)
ACTION = re.compile(
    r"^(?:(?:in this role|as [^,]{2,60}),? )?(?:you(?:['’]ll| will| are)|"
    r"build|drive|manage|lead|develop|deliver|own|partner|analyze|collaborate|work|create|design|support|"
    r"execute|implement|identify|coordinate|serve|maintain|ensure|provide|monitor|oversee|act|conduct|"
    r"help|track|plan|evaluate|translate|define|engage|establish|optimize|architect|resolve|guide|"
    r"meet|interact|investigate|repair|improve|write|scale|launch|perform|use|research|present|advise|champion|teach|facilitate)\b", re.I)
ROLE = re.compile(r"\b(?:you(?:['’]ll| will)|responsible for|will (?:cover|be|lead|own|work|manage|help|drive|build))\b", re.I)
CUE = re.compile(r'\b(?:experience (?:in|with)|proficien\w*|must|requires?|required|knowledge of|familiarity with|expertise in)\b', re.I)
EXTRA = re.compile(r'\b(?:customer success|customer service|customer support|problem[ -]solving|presentation skills|'
                   r'analytical skills|attention to detail|agile|scrum|jira|zendesk|hubspot|PMP|B2B|B2C|'
                   r'enterprise sales|product marketing|go[ -]to[ -]market|revenue operations|digital marketing|recruiting|sales operations|'
                   r'forklift licen[sc]e|analytics|cybersecurity|automation|change management|program management|people management|time management|product development|'
                   r'solutions engineering|customer experience|technical writing|Google Sheets|Microsoft Excel|CAPM|cURL|'
                   r'data engineering|generative AI|data science|Linux|Ruby|Node\.js|Kafka|SAP|ERP|ETL|HTML|CSS)\b', re.I)


def normalize(text):
    return ' ' + ' '.join(re.findall(r'[\w+#]+', text.casefold())) + ' '


@dataclass(frozen=True)
class Evidence:
    text: str
    years: float | None
    key: str


def evidence(store, scope, profile=None):
    facts = profile_summary(store, scope, interview_examples=True)['facts']
    values = [str(f['value']) for f in facts]
    if profile:
        values.extend([*profile.skills, *profile.domains])
    text = '\n'.join(sorted(set(values)))
    text = re.sub(r'\bgo[ -](?:live|to|forward|ahead|getter|between)\b', '', text, flags=re.I)
    text = normalize(re.sub(r'\bgo\b', '', text).replace('Golang', 'Go'))
    years = profile.years.experience if profile and profile.years else None
    return Evidence(text, years, hashlib.sha256(f'v3:{years}:{text}'.encode()).hexdigest())


IGNORE = re.compile(
    r"^(?:no |you want to |you will |we |our |(?:the )?company )|\b(?:not required|no experience|don.t need|"
    r"specializes in|is a (?:leading|network)|recruiting process|hiring process|who we hire|"
    r"recruiting for|hiring for|experience hiring|worked alongside|collaborat(?:ed|ing) with|experience recruiting|years recruiting|application process|"
    r"interview process|consideration for employment|accommodation|applying for)\b", re.I)
OPTION = re.compile(r"\b(?:an? (?:advantage|asset|plus)|ideally|a bonus|preferred|desirable)\b", re.I)
SPLIT_OPTION = re.compile(r"[,;]\s*(?:preferably|ideally|bonus|nice to have)\b", re.I)


def qualifications(line, section, chips, candidate):
    if IGNORE.search(line):
        return
    if re.search(r'\b(?:across|alongside|with) .{0,100}\bteams?\b', line, re.I):
        return
    split = SPLIT_OPTION.search(line)
    optional = section == 'preferred' or OPTION.search(line) or _PREFERRED.search(line)
    terms = sorted((m for pattern in (_SKILL, EXTRA) for m in pattern.finditer(line)), key=lambda m: m.start())
    for start, labels in alternatives(line, terms):
        label = ' or '.join(labels)
        key = normalize(label)
        preferred = (start > split.start() if split else bool(optional)) or section == 'preferred'
        if key in chips and (preferred or not chips[key][0]):
            continue
        matched = next((term for term in labels if normalize(term) in candidate.text), None)
        chips[key] = (preferred, dict(
            label=label, status='matched' if matched else 'gap',
            evidence=short_excerpt(line[max(0, start - 90):]),
            reason=f'Your profile mentions {matched}.' if matched else 'No matching profile evidence.'))


def alternatives(line, terms):
    group = []
    end = 0
    examples = re.search(r'\b(?:such as|tools like|e\.g\.|for example)\s*', line, re.I)
    for match in terms:
        if match.start() < end or examples and match.start() >= examples.end():
            continue
        end = match.end()
        if match[0].lower() in ('operations', 'leadership', 'documentation', 'recruiting') or match[0] in ('go', 'excel'):
            continue
        if re.search(r'(?:than typical|compared to|their|our) $', line[:match.start()], re.I):
            continue
        if group:
            separator = line[group[-1].end():match.start()].strip().lower()
            if separator in ('/', 'and/or'):
                for item in group[:-1]:
                    yield item.start(), [item[0]]
                group = group[-1:]
            if separator in ('or', ', or', '/', 'and/or', ', or similar', ', or another', 'or similar'):
                yield group[0].start(), [item[0] for item in group] + [match[0]]
                group = []
                continue
            if separator != ',':
                for item in group:
                    yield item.start(), [item[0]]
                group = []
        group.append(match)
    for item in group:
        yield item.start(), [item[0]]


def extract(job, candidate):
    section = None
    duties, chips = [], {}
    description = job.get('description') or ''
    for raw in re.split(r'\n|(?<!i\.e\.)(?<!e\.g\.)(?<=[.!?])\s+|[•●·]', description):
        line = tidy(raw)
        if not line:
            continue
        header, _, body = line.partition(':')
        header = header.strip('“”"')
        match = HEADER.match(header) if len(header) <= 70 else None
        if match and (match.end() == len(header) or header.lower().startswith('what we')
                      or match.lastgroup != 'required' and len(header.split()) <= 7 and not header.endswith('.')):
            section = match.lastgroup
            line = body.strip()
            if not line:
                continue
        noise = NOISE.search(line)
        if noise and not re.search(r'years? of experience', line, re.I):
            continue
        if section in ('required', 'preferred') or CUE.search(line) or _PREFERRED.search(line) or OPTION.search(line):
            qualifications(line, section, chips, candidate)
        if len(line.split()) < 5 or noise or re.search(r'you(?: will|.ll)$', line, re.I):
            continue
        if section in ('required', 'preferred') and not ROLE.search(line):
            continue
        action = ACTION.search(line)
        if action or ROLE.search(line) or section == 'duties' and (raw.strip().startswith(('-', '*')) or line.startswith('You ')):
            duties.append((int(bool(action)) + int(section == 'duties'), line))
    duties.sort(key=lambda item: -item[0])
    sentences = list(dict.fromkeys(line.rstrip('.;') for _, line in duties))
    brief = short_excerpt('. '.join(sentences[:2]) + '.', 240) if sentences else ''
    required = [c for optional, c in chips.values() if not optional][:8]
    preferred = [c for optional, c in chips.values() if optional][:5]
    return brief, required, preferred


def grade(job, candidate):
    brief, required, preferred = extract(job, candidate)
    title = set(re.findall(r'\w{3,}', job.get('title', '').lower())) - {
        'the', 'and', 'for', 'remote', 'senior', 'junior', 'staff', 'principal'}
    role = sum(f' {word} ' in candidate.text for word in title) / max(1, len(title))
    # Weight explicit requirements twice as heavily as preferences. Two neutral
    # observations keep a single keyword from deciding the entire score.
    signals = [role, role, .5, .5]
    for chip in required * 2 + preferred:
        signals.append(chip['status'] == 'matched')
    minimum = job.get('experience_years_min')
    if minimum and candidate.years is not None:
        signals.extend([min(1, candidate.years / minimum)] * 2)
    score = round(100 * sum(signals) / len(signals))
    return score, dict(fit_key=candidate.key, brief=brief or 'See the posting for role duties.',
                       required_skills=required, preferred_skills=preferred)


def refresh_fit(store, scope, search_id, candidate):
    with store.db() as db:
        rows = db.execute("""SELECT id,posting,assessment FROM finder_jobs WHERE scope=? AND search_id=?
            AND (overall IS NULL OR json_extract(assessment,'$.fit_key') <> ?)""",
            (scope, search_id, candidate.key)).fetchall()
    updates = []
    for row in rows:
        score, details = grade(json.loads(row['posting']), candidate)
        updates.append((score, score, json.dumps(details), scope, row['id'], row['assessment']))
    if updates:
        with store.db() as db:
            db.executemany("""UPDATE finder_jobs SET score=?,overall=?,assessment=json_patch(coalesce(assessment,'{}'),?)
                WHERE scope=? AND id=? AND assessment IS ?""", updates)
