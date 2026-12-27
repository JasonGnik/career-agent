"""Local evidence coverage for Finder and Review."""
import hashlib
import json
import re
from functools import cached_property
from dataclasses import dataclass

from .dossier import _SKILL, _PREFERRED
from .profile import profile_summary
from .snapshot import short_excerpt, tidy
from .titles import title_phrase

HEADINGS = {
    'preferred': r'bonus points|what makes you stand out|preferred background|it would be great if|your differentiators|desired skills|(?:strongly |additional )?preferred(?: skills| qualifications| requirements| experience)?|bonus|nice[- ]to[- ]haves?|extra (?:points|credit)|desirable|brownie points',
    'required': r'what we expect|what makes you a fit|what you.{0,6}ll need|what you.{0,6}ll bring|what it takes|experience and skills|(?:minimum |basic |key |job |required )?(?:requirements?|qualifications?|skills|competencies)|'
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
                   r'healthcare|EHR|EMR|electronic health records?|software as a service|client success|relationship management|'
                   r'account manager|customer onboarding|client implementation|customer facing|client facing|project manager|'
                   r'stakeholder engagement|product adoption|customer retention|renewals|cross.functional|business intelligence|'
                   r'process optimization|workflow design|requirements gathering|solution design|pre.sales|sales enablement|'
                   r'public speaking|training|sales strategy|pipeline management|data migration|business analysis|'
                   r'data engineering|generative AI|data science|Linux|Ruby|Node\.js|Kafka|SAP|ERP|ETL|HTML|CSS)\b', re.I)


def normalize(text):
    return ' ' + ' '.join(re.findall(r'[\w+#]+', text.casefold())) + ' '


def posting_hash(job):
    inputs = [job.get(k) for k in ('company', 'title', 'description', 'experience_years_min')]
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()


def register_posting_hash(db):
    db.create_function('posting_hash', 1, lambda raw: posting_hash(json.loads(raw)), deterministic=True)


def fact_text(value):
    value = re.sub(r'\bgo[ -](?:live|to|forward|ahead|getter|between)\b', '', value, flags=re.I)
    return normalize(re.sub(r'\bgo\b', '', value).replace('Golang', 'Go'))


@dataclass(frozen=True)
class Evidence:
    text: str
    years: float | None
    key: str
    facts: tuple[str, ...] = ()
    has_resume: bool = False

    @cached_property
    def title_words(self):
        return set(title_phrase(self.text).split())

    @cached_property
    def indexed(self):
        return [(fact_text(value), value) for value in self.facts] or [(self.text, self.text)]


def evidence(store, scope, profile=None):
    summary = profile_summary(store, scope, interview_examples=True)
    values = [str(f['value']) for f in summary['facts']]
    if profile:
        values.extend([*profile.skills, *profile.domains])
    facts = tuple(sorted(set(values), key=lambda v: (-len(v), v)))
    text = fact_text('\n'.join(facts))
    years = profile.years.experience if profile and profile.years else None
    return Evidence(text, years, hashlib.sha256(f'v7:{years}:{facts}'.encode()).hexdigest(), facts,
                    has_resume=bool(summary['resume_name']))


# Each pattern must hold within one fact. A job title alone doesn't imply account ownership.
RELATED = {
    'customer facing': r'client facing|presented.{0,180}(?:client|hospital leadership)|demonstrations? to .{0,60}(?:users|customers)|customer meetings',
    'implementation': r'implement(?:ed|ing)|cutover|software rollout',
    'consulting': r'consultant|advised .{0,45}(?:customers|clients)|implementation.{0,220}presented.{0,130}hospital leadership',
    'customer success': r'client success|customer adoption|customer retention|(?:customer|hospital) implementation.{0,350}(?:resolve|training|end users)',
    'account management': r'account manager|managed .{0,45}(?:accounts|client relationships)|owned .{0,35}(?:renewals|book of business)',
    'saas': r'software as a service|subscription based software|cloud hosted (?:software|platform)',
    'project management': r'project manager|led .{0,50}implementation',
    'stakeholder management': r'briefed leadership|presented .{0,120}leadership|stakeholder engagement',
    'healthcare': r'hospitals?|clinical staff|electronic health records?',
    'communication': r'presented|briefed leadership|presentations?',
    'data visualization': r'power bi dashboards|tableau dashboards',
}
ALIASES = {'client facing': 'customer facing', 'client success': 'customer success',
           'software as a service': 'saas', 'account manager': 'account management',
           'project manager': 'project management', 'microsoft excel': 'excel',
           'apis': 'api', 'stakeholder engagement': 'stakeholder management'}


def concept(label):
    term = normalize(label).strip()
    return ALIASES.get(term, term)


def support(label, candidate):
    term = concept(label)
    literal = normalize(label)
    for text, value in candidate.indexed:
        if literal in text or f' {term} ' in text:
            return short_excerpt(value)
    pattern = RELATED.get(term)
    if pattern:
        for text, value in candidate.indexed:
            if match := re.search(r'\b(?:' + pattern + r')\b', text):
                start = value.rfind(' ', 0, max(0, match.start() - 45)) + 1
                return 'Related experience: ' + short_excerpt(value[start:], 210)
    return None


def company_line(job):
    name = re.escape(job.get('company') or '')
    intro = re.compile(rf"^(?:{name}|we) (?:is (?:an?|the)|are (?:an?|the)|builds?|develops?|provides?|"
                       r"helps?|makes?|creates?|offers?|operates?|powers?|connects?|delivers?|enables?|is building)\b", re.I)
    for raw in re.split(r'\n|(?<=[.!?])\s+', job.get('description') or ''):
        line = tidy(raw)
        if intro.search(line) and len(line.split()) >= 6 and not re.search(
                r'equal opportunity|employer|hiring|seeking|looking for|on behalf|team of|great place|honoree|award.winning workplace', line, re.I):
            return line if line.endswith(('.', '!', '?')) else line + '.'
    return ''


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
    split = SPLIT_OPTION.search(line)
    optional = section == 'preferred' or OPTION.search(line) or _PREFERRED.search(line)
    terms = sorted((m for pattern in (_SKILL, EXTRA) for m in pattern.finditer(line)), key=lambda m: (m.start(), -len(m[0])))
    for start, labels in alternatives(line, terms):
        label = ' or '.join(labels)
        key = concept(label)
        preferred = (start > split.start() if split else bool(optional)) or section == 'preferred'
        if key in chips and (preferred or not chips[key][0]):
            continue
        matched = next((reason for term in labels if (reason := support(term, candidate))), None)
        chips[key] = (preferred, dict(
            label=label, status='matched' if matched else 'gap',
            evidence=short_excerpt(line[max(0, start - 90):]),
            reason=matched or 'No matching profile evidence.'))


def alternatives(line, terms):
    def emit(items, choice):
        if choice:
            yield items[0].start(), [item[0] for item in items]
        else:
            for item in items:
                yield item.start(), [item[0]]

    group = []
    end = 0
    choice = examples = False
    for match in terms:
        if match.start() < end:
            continue
        end = match.end()
        if match[0].lower() in ('operations', 'leadership', 'documentation', 'recruiting') or match[0] in ('go', 'excel'):
            continue
        if re.search(r'(?:than typical|compared to|their|our) $', line[:match.start()], re.I):
            continue
        if group:
            separator = line[group[-1].end():match.start()].strip().lower()
            if separator in ('/', 'and/or') and not choice:
                for item in group[:-1]:
                    yield item.start(), [item[0]]
                group = group[-1:]
            if separator in ('or', ', or', '/', 'and/or', ', or similar', ', or another', 'or similar'):
                choice = True
            elif not (separator == ',' and not choice or examples and separator in (',', 'and', ', and')):
                yield from emit(group, choice)
                group = []
        if not group:
            examples = bool(re.search(r'\b(?:such as|tools like|e\.g\.|for example)[:,]?\s*$', line[:match.start()], re.I))
            choice = examples
        group.append(match)
    yield from emit(group, choice)


def extract(job, candidate):
    section = None
    duties, chips, implied = [], {}, {}
    description = job.get('description') or ''
    for raw in re.split(r'\n|(?<!i\.e\.)(?<!e\.g\.)(?<=[.!?])\s+|[•●·]', description):
        line = tidy(raw)
        if not line:
            continue
        header, _, body = line.partition(':')
        header = header.strip('“”"?!')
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
        if (section in ('required', 'preferred') or CUE.search(line)
                or _PREFERRED.search(line) or OPTION.search(line)):
            qualifications(line, section, chips, candidate)
        elif section == 'duties' and ACTION.search(line) and not line.lower().startswith('you'):
            qualifications(line, section, implied, candidate)
        if len(line.split()) < 5 or noise or re.search(r'you(?: will|.ll)$', line, re.I):
            continue
        if section in ('required', 'preferred') and not ROLE.search(line):
            continue
        action = ACTION.search(line)
        if action or ROLE.search(line) or section == 'duties' and (raw.strip().startswith(('-', '*')) or line.startswith('You ')):
            duties.append((int(bool(action)) + int(section == 'duties'), line))
    duties.sort(key=lambda item: -item[0])
    sentences = list(dict.fromkeys(line.rstrip('.;') for _, line in duties))
    brief = '. '.join(sentences[:2]) + '.' if sentences else ''
    required = [c for optional, c in chips.values() if not optional][:8]
    if not required:
        required = [chip for key, (_, chip) in implied.items() if key not in chips][:8]
    preferred = [c for optional, c in chips.values() if optional][:5]
    return brief, required, preferred


def grade(job, candidate, cached=None):
    brief, required, preferred = extract(job, candidate)
    company = company_line(job)
    if cached:
        if not (cached.get('company_summary') or '').endswith('…'):
            company = cached.get('company_summary') or company
        if not (cached.get('role_summary') or '').endswith('…'):
            brief = cached.get('role_summary') or brief

        def rematch(chip):
            reason = next((r for label in chip['label'].split(' or ') if (r := support(label, candidate))), None)
            return dict(chip, status='matched' if reason else 'gap', reason=reason or 'No matching profile evidence.')

        required = [rematch(c) for c in cached.get('required_skills', [])] or required
        preferred = [rematch(c) for c in cached.get('preferred_skills', [])] or preferred
        mandatory = {concept(c['label']) for c in required}
        preferred = [c for c in preferred if concept(c['label']) not in mandatory]
    words = title_phrase(job.get('title', '')).split()
    title = {word for word in words if len(word) >= 3 or word in {
        'ai', 'ml', 'it', 'qa', 'ux', 'ui', 'hr', 'bi', 'pr', 'pm', 'c#', 'go'}}
    title -= {'the', 'and', 'for', 'remote', 'senior', 'junior', 'staff', 'principal', 'iii'}
    role = len(title & candidate.title_words) / max(1, len(title))
    # Weight explicit requirements twice as heavily as preferences. Two neutral
    # observations keep a single keyword from deciding the entire score.
    signals = [role, role, .5, .5]
    for chip in required * 2 + preferred:
        signals.append(chip['status'] == 'matched')
    minimum = job.get('experience_years_min')
    if minimum and candidate.years is not None:
        signals.extend([min(1, candidate.years / minimum)] * 2)
    score = round(100 * sum(signals) / len(signals))
    if not company:
        company = f"{job.get('company') or 'The employer'} is the listed employer. See the full posting for company details."
    if not brief:
        brief = f"See the full posting for the duties of this {job.get('title') or 'position'}."
    return score, dict(fit_key=candidate.key, posting_hash=posting_hash(job),
                       company_summary=company, role_summary=brief,
                       brief=brief,
                       required_skills=required, preferred_skills=preferred)


def refresh_fit(store, scope, search_id, candidate, *, scored_only=False):
    # Preserve legacy rankings until we have both posting text and a selected résumé.
    with store.db() as db:
        register_posting_hash(db)
        rows = db.execute("""SELECT f.id, posting, assessment, c.payload AS cached FROM finder_jobs f
            LEFT JOIN records c ON c.scope=f.scope AND c.kind='card_extraction' AND c.id=posting_hash(f.posting)
            WHERE f.scope=:scope AND search_id=:search
            AND (NOT :scored_only OR overall IS NOT NULL)
            AND (overall IS NULL OR json_extract(assessment,'$.fit_key') <> :key
                OR (:has_resume AND (assessment IS NULL OR assessment='{}')
                    AND trim(json_extract(posting,'$.description')) <> '')
                OR (json_extract(assessment,'$.fit_key') IS NOT NULL
                    AND json_extract(assessment,'$.posting_hash') IS NOT posting_hash(f.posting)))""",
            dict(scope=scope, search=search_id, key=candidate.key, scored_only=scored_only,
                 has_resume=candidate.has_resume and bool(candidate.facts))).fetchall()
    updates = []
    for row in rows:
        score, details = grade(json.loads(row['posting']), candidate, json.loads(row['cached'] or 'null'))
        updates.append((score, score, json.dumps(details), scope, row['id'], row['assessment'], row['posting']))
    if updates:
        with store.db() as db:
            db.executemany("""UPDATE finder_jobs SET score=?,overall=?,assessment=json_patch(coalesce(assessment,'{}'),?)
                WHERE scope=? AND id=? AND assessment IS ? AND posting=?""", updates)
