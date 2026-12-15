"""Candidate-independent requirements and deterministic skill matching."""
import re
from dataclasses import dataclass

from ..experience import NUMBERS, OPTIONAL


@dataclass(frozen=True)
class ManagementRequirement:
    preferred: bool
    team_size: int | None


NUMBER = r'(?:\d{1,3}|' + '|'.join(NUMBERS[1:]) + r')'
SIZE = NUMBER + r'(?:\s*[-–]\s*\d+)?\+?'
MANAGEMENT = re.compile(
    r'\b(?:people[- ]management|staff reviews|team utilization|performance reviews for|'
    r'manag(?:e[sd]?|ing) people|direct reports?|'
    r'(?:conduct|perform|deliver|complete|own) (?:annual |team )*(?:staff |employee |performance |year.end )reviews|'
    r'(?:manage[sd]?|managing|lead(?:s|ing)?|led|supervis(?:e[sd]?|ing)|coach(?:ing)?,? and develop|'
    r'lead(?:ing) and develop(?:ing)?) (?:an? |the |our )?'
    r'(?:(?!(?:by|from|across|with|and|for|of)\b)[\w-]+ ){0,3}(?:teams?|staff|employees))\b', re.I)
REPORTS = re.compile(
    rf'\bteam of {SIZE}(?!\w)|\b{SIZE} direct reports?\b|\b{NUMBER}\+ reports\b|'
    rf'\b(?:manag(?:e[sd]?|ing)|supervis(?:e[sd]?|ing)|lead(?:s|ing)?) {SIZE} (?:[\w-]+ ){{0,2}}'
    r'(?:employees|staff|people|team members|reports|engineers|specialists|analysts|managers|consultants|reps)\b', re.I)
COUNT = re.compile(rf'\b({NUMBER})\b', re.I)
NON_MANAGER = re.compile(
    r'\b(?:no direct reports?|without (?:any )?direct reports?|no (?:prior )?(?:people[- ])?management|'
    r'grow into|cross.functional|project teams?|team projects?|by influence|matrixed|teams? of stakeholders)\b', re.I)
PREFERRED = re.compile(r'(?:preferred|desired|ideal|optional|bonus|nice[ -]to[ -]have)'
                       r'(?: qualifications| experience| skills| requirements)?', re.I)
REQUIRED = re.compile(r"^(?:(?:minimum|required|basic|key) )?(?:qualifications|requirements|skills|experience)$"
                      r"|^(?:must.haves?|what you bring|what you.ll need|what we.re looking for|required)$", re.I)
CUE = re.compile(r'\b(?:experience|years?|yrs?|proficien\w*|expert\w*|knowledge|background|must|'
                 r'adoption|deployments|onboarding|implementation|understanding|hands.on|familiarity|'
                 r'strong|skilled|required|fluency|track record)\b', re.I)


def words(text: str) -> str:
    return ' ' + ' '.join(re.findall(r'[\w+#]+', text.casefold())) + ' '


def requirements(title: str, text: str) -> tuple[tuple[ManagementRequirement, ...], tuple[str, ...]]:
    management = []
    skills = [words(title)] if title else []
    section = None
    for raw in text.replace('*', '').splitlines():
        line = raw.strip(' #\t•-:')
        if not line:
            continue
        if REQUIRED.fullmatch(line):
            section = 'required'
            continue
        if PREFERRED.fullmatch(line):
            section = 'preferred'
            continue
        if re.fullmatch(r'benefits|responsibilities|what you.ll do|about us|compensation|the role', line, re.I):
            section = None
        for clause in re.split(r';|(?<=[.!?])\s+|,\s+(?=ideally|preferably)', line, flags=re.I):
            preferred = bool(section == 'preferred' or OPTIONAL.search(clause))
            size = REPORTS.search(clause)
            explicit = size and not size[0].lower().startswith('team of')
            manages = explicit or (MANAGEMENT.search(clause) and not NON_MANAGER.search(clause))
            if manages and not re.search(r'\b(?:not required|(?:no|zero|0) direct reports?)\b', clause, re.I):
                count = None
                if size:
                    value = COUNT.search(size[0])[1].lower()
                    count = int(value) if value.isdigit() else NUMBERS.index(value)
                management.append(ManagementRequirement(preferred, count))
            if preferred or re.search(r"\b(?:no .{0,50}required|don.t need|not necessary)\b", clause, re.I):
                continue
            if section == 'required' or CUE.search(clause[:65]):
                if re.match(r"(?:our |join |passion for|we |you.ll |lead |build |develop |maintain )", clause, re.I):
                    continue
                skills.append(words(clause))
    return tuple(management), tuple(skills)


# Correlated terms give domain credit without asserting a specific credential.
DOMAINS = (
    ('clinical systems', 'hospital systems', 'healthcare', 'healthcare it', 'health tech', 'ehrs', 'health it',
     'epic', 'ehr', 'emr', 'hl7', 'fhir', 'electronic health records'),
    ('implementation', 'implementations', 'onboarding', 'implementing', 'software rollout', 'enterprise rollouts',
     'adoption', 'deployments', 'client launch', 'go live'),
    ('client facing', 'customer facing', 'client services', 'customer success', 'client management',
     'customer support', 'technical account management', 'professional services', 'client success', 'customer onboarding'),
    ('project management', 'project delivery', 'project coordination', 'project planning', 'project manager',
     'program management', 'project plans'),
    ('backend', 'back end', 'backend services', 'software engineering', 'software development', 'server side',
     'rest apis', 'distributed systems', 'microservices'),
    ('teaching', 'teacher', 'training materials', 'product education', 'k 12', 'train customers',
     'customer training', 'workshops', 'instructional design', 'curriculum development', 'training delivery'),
)
SPECIALTIES = (
    ('sox', 'financial statement audits', 'sarbanes oxley'),
    ('power systems', 'electrical engineering', 'grid modeling'),
    ('metrology', 'industrial ct', 'dimensional inspection'),
    ('pharmacy', 'pharmacist'), ('data center power', 'power and cooling', 'rack level power'),
    ('cybersecurity', 'cyber security', 'security operations', 'penetration testing'),
    ('webflow',), ('workforce management', 'wfm'), ('integrated payments', 'integrated payment'),
    ('systems administration', 'system administration', 'sysadmin', 'active directory', 'windows server', 'azure'),
    ('simulation models', 'simulation modeling', 'simulation engineering', 'modeling and simulation'),
    ('machine learning', 'ai ml', 'model training', 'deep learning', 'rag', 'pytorch'),
    ('clinical trial', 'clinical trials', 'clinical research'), ('occupational health',),
    ('embedded systems', 'firmware'),
    ('mechanical engineering', 'mechanical design', 'computational fluid dynamics', 'cfd'),
    ('semiconductor', 'semiconductors', 'photonics'), ('oil and gas', 'oil gas', 'petroleum engineering'),
    ('software engineering', 'software engineer', 'software development', 'programming', 'coding',
     'python', 'javascript', 'typescript', 'java', 'backend', 'back end', 'full stack'),
    ('hardware deployment', 'commissioning', 'industrial automation'),
    ('quota carrying', 'sales quota', 'closing large deals'),
    ('laboratory experience', 'lab experience', 'laboratory setting', 'lab or research setting'),
    ('credit risk', 'fraud risk', 'risk modeling'), ('pharma', 'biotech', 'medtech'),
    ('enterprise security', 'endpoint security', 'cmmc', 'nist sp 800 171'),
    ('kubernetes', 'openshift', 'container orchestration'),
    ('recruiter', 'recruiting operations', 'talent acquisition'), ('academic technology', 'edtech'),
    ('revenue recognition', 'margin management'), ('robotics', 'autonomous vehicles'),
    ('accounting', 'cpa'), ('actuarial', 'actuary'),
)


ALTERNATIVE = re.compile(r'\b(?:selling to|working with or supporting|one or more of|customers include|'
                         r'one of the following|such as)\b', re.I)
EXPERT = re.compile(r'\b(?:expert(?:ise)? in|expert level|mastery of|proficiency in) '
                    r'[\w+#]+(?: [\w+#]+){0,2}(?: required)? $')


def skill_fit(phrases: tuple[str, ...], skills: list[str]) -> int:
    known = {words(skill) for skill in skills if skill.strip()}
    if not known or not phrases:
        return 0
    profile = '|'.join(known)
    required = '|'.join(phrases)
    core = '|'.join(line for line in phrases if not ALTERNATIVE.search(line))
    overlap = sum(term in required for term in known)
    matches = 0
    gap = False
    for group in SPECIALTIES:
        if not any(f' {term} ' in core for term in group):
            continue
        if any(f' {term} ' in profile for term in group):
            matches += 1
        else:
            gap = True
    for group in DOMAINS:
        if any(f' {term} ' in required for term in group) and any(f' {term} ' in profile for term in group):
            overlap += 1
    if not overlap and any(EXPERT.search(line) for line in phrases):
        gap = True
    if gap and not matches:
        return 1
    return int(gap) - overlap - matches


def management_gap(requirements: tuple[ManagementRequirement, ...], experience: str | None) -> int:
    if experience is None or experience == 'managed_5_plus':
        return 0
    return max((1 if r.preferred else 2 for r in requirements
                if experience in ('none', 'informal_lead') or (r.team_size or 0) >= 5), default=0)
