"""Fictional candidates. Build scripts and answer keys separately from the extraction path."""
from dataclasses import dataclass
from datetime import date, timedelta

from career_agent.application_intake import EEO


@dataclass(frozen=True)
class Career:
    role: str
    previous: str
    domain: str
    major: str
    skills: tuple[str, str]
    extra: str
    result: str
    related: str


# The independent judge checks title vocabulary for the occupation, including
# alternatives outside the Finder family catalog. Never include it in a prompt.
CAREERS = {
    'implementation': Career(
        'Implementation Specialist', 'Support Analyst', 'SaaS', 'Information Systems',
        ('SQL', 'Salesforce'), 'Postman', 'Launched 36 client integrations',
        'solutions|integration|deployment|customer success|customer engineer|technical account|professional services|sales engineer|support|systems analyst'),
    'nurse': Career(
        'Registered Nurse', 'Nursing Assistant', 'Healthcare', 'Nursing',
        ('Epic', 'BLS'), 'ACLS', 'Coordinated care for 28 patients',
        'nurs|\\brn\\b|clinical|case manag|patient|care coord|care manag|triage|health|infusion'),
    'welder': Career(
        'Welder', 'Metalworker', 'Manufacturing', 'Welding',
        ('MIG', 'TIG'), 'plasma cutting', 'Fabricated 80 steel frames',
        'weld|fabricat|fitter|metal|millwright|ironwork|pipe|machin|assembly|brazer|structural'),
    'marketing': Career(
        'Marketing Specialist', 'Copywriter', 'Retail', 'Communications',
        ('HubSpot', 'SEO'), 'Mailchimp', 'Increased email conversions by 17%',
        'market|campaign|content|brand|growth|demand|communications|email|digital|seo|social media|advertising|copywrit|crm'),
    'analyst': Career(
        'Data Analyst', 'Reporting Associate', 'Banking', 'Statistics',
        ('Python', 'Tableau'), 'SQL', 'Automated 14 risk dashboards',
        'analyst|analytics|business intelligence|\\bbi\\b|reporting|visualization|data|insights|dashboard'),
    'teacher': Career(
        'Science Teacher', 'Tutor', 'Education', 'Biology',
        ('Canvas', 'Moodle'), 'Kahoot', 'Designed 23 lab activities',
        'education|teacher|teaching|learn|instruction|curriculum|tutor|training|instructor|stem|science|academic'),
    'logistics': Career(
        'Logistics Coordinator', 'Warehouse Clerk', 'Distribution', 'Supply Chain',
        ('SAP', 'Excel'), 'NetSuite', 'Reduced shipping delays by 13%',
        'distribution|logistics|inventory|supply|shipping|transport|fulfill|warehouse|freight|operations|dispatch|procurement|purchasing|materials'),
    'design': Career(
        'UX Designer', 'Graphic Designer', 'Publishing', 'Design',
        ('Figma', 'Illustrator'), 'Sketch', 'Tested 32 interactive prototypes',
        'design|ux|ui|interaction|usability|user research|creative|graphic|user experience|accessibility'),
    'accounting': Career(
        'Accountant', 'Bookkeeper', 'Finance', 'Accounting',
        ('QuickBooks', 'Excel'), 'Xero', 'Reconciled 45 accounts',
        'audit|ledger|tax|payroll|bookkeep|account|billing|financ|controller|treasury'),
    'chef': Career(
        'Sous Chef', 'Line Cook', 'Hospitality', 'Culinary Arts',
        ('HACCP', 'ServSafe'), 'baking', 'Planned 27 seasonal menus',
        'chef|cook|kitchen|food|culinary|catering|restaurant|banquet|pastry|baker'),
    'electrician': Career(
        'Electrician', 'Electrical Apprentice', 'Construction', 'Electrical Technology',
        ('PLC', 'wiring'), 'AutoCAD', 'Installed 68 control panels',
        'electric|controls?|automation|instrument|maintenance|industrial|panel|field service|technician|wire'),
    'translator': Career(
        'Translator', 'Interpreter', 'Localization', 'Linguistics',
        ('Trados', 'Spanish'), 'memoQ', 'Translated 70 training manuals',
        'translat|interpret|localization|lingui|language|bilingual|spanish|editor|terminolog|transcreation'),
    'chemist': Career(
        'Analytical Chemist', 'Lab Technician', 'Cosmetics', 'Chemistry',
        ('HPLC', 'GC-MS'), 'LIMS', 'Validated 19 testing methods',
        'chem|lab|quality|research|scientist|validation|formulation|analytical|instrument|qc'),
    'recruiter': Career(
        'Recruiter', 'HR Assistant', 'Staffing', 'Psychology',
        ('Greenhouse', 'Workday'), 'Lever', 'Placed 57 candidates',
        'talent|sourc|recruit|staff|hiring|people|human resources|hr|candidate|employment'),
    'developer': Career(
        'Backend Developer', 'QA Tester', 'Insurance', 'Computer Science',
        ('Go', 'Redis'), 'Kubernetes', 'Migrated 15 payment services',
        'engineer|backend|software|platform|developer|devops|cloud|infrastructure|programmer'),
    'mechanic': Career(
        'Diesel Mechanic', 'Shop Assistant', 'Transportation', 'Automotive Technology',
        ('hydraulics', 'Cummins'), 'welding', 'Rebuilt 38 truck engines',
        'diesel|mechanic|technician|equipment|automotive|fleet|engine|service|maintenance'),
}


@dataclass
class Persona:
    name: str
    resume: str
    replies: dict[str, str]
    followups: dict[str, str]
    truth: dict
    omitted: set[str]
    career: Career

    def answer(self, question):
        keys = question['keys']
        if question['round'] == 1:
            for key in keys:
                if key in self.replies:
                    return self.replies[key]
        # Re-use the original answer for that topic if asked to clarify it.
        return ' '.join(dict.fromkeys(self.followups.get(key, 'Skip') for key in keys))


def candidate(name):
    job = CAREERS[name]
    index = list(CAREERS).index(name)
    variant = index % 4
    years = (2, 4, 6, 8)[variant]
    full_name = f'{name.title()} Example'
    email = f'{name}@example.test'
    phone = f'+1 312-555-01{index:02d}'
    linkedin = f'https://www.linkedin.com/in/synthetic-{name}'
    website = f'https://{name}.example.test'
    github = f'https://github.com/synthetic-{name}'
    portfolio = website + '/work'
    street = f'{701 + index} Example Street'
    degree = ('BS', 'BS', 'Associate', 'BA')[variant]
    location = 'Chicago, IL'
    employer = f'Example {job.domain}'
    previous = 'Sample Works'
    school = 'Fictional College'
    dates = f'August {2026 - years - 4} to May {2026 - years}'
    start, end = f'June {2026 - years}', f'May {2027 - years}'
    links = [linkedin, website, portfolio, github]
    resume = '\n'.join([
        full_name, f'{email} | {phone} | {location}', ' '.join(links[:variant + 1]),
        f'{years} years of relevant experience in {job.domain}.',
        f'Skills: {", ".join(job.skills)}', 'Experience',
        f'{job.role} | {employer} | June {2027 - years} to Present', job.result + '.',
        f'{job.previous} | {previous} | {start} to {end}', 'Documented procedures and trained peers.',
        'Education', f'{degree} in {job.major} | {school} | {dates}',
    ])
    wanted = [job.role]
    if name == 'implementation':
        wanted = ['Implementation', 'Onboarding', 'Forward Deployed Engineer', 'Technical Consultant']
    levels = (['associate'], ['mid_senior_level'], ['associate'], ['mid_senior_level'])[variant]
    role = (
        'um yeah ' + ', '.join(wanted) + ' please. Associate level, full-time only.',
        f'{job.role}, mid to senior, either full-time or part-time.',
        f'I want a {job.role} job, full-time at associate level.',
        f'Maybe freelance? Actually only full time, mid-senior {job.role} positions.',
    )[variant]

    where = (
        'Chicago, then remote US, then SF and NYC tied for third. Open to hybrid and on-site too. I would move.',
        'On-site in Boston only. No relocation.',
        'Denver first then Seattle, both on-site. Yes I would relocate.',
        'Remote US only, not relocating.',
    )[variant]
    tiers = (
        [['chicago_il'], ['remote_us'], ['san_francisco_bay_area', 'new_york_ny']],
        [['boston_ma']], [['denver_co'], ['seattle_wa']], [['remote_us']],
    )[variant]
    if variant:
        location = ('', 'Boston, MA', 'Denver, CO', 'Seattle, WA')[variant]
        resume = resume.replace('Chicago, IL', location)
    city, state = location.split(', ')
    zip_code = ('60601', '02110', '80202', '98101')[variant]
    where += ' I prefer 10% travel, 25% maximum.'
    experience = (
        f'oh I also use {job.extra} and um I have 2 years but could apply to 4-5. No management.',
        f'Add {job.extra}. I managed three direct reports. Two extra years is fine.',
        f'Also {job.extra}. Never managed anyone. My cutoff is 7 years required.',
        f'{job.extra} too. Managed 8 people. Stretch by 2 years.',
    )[variant]
    floor = (85, 90, 65, 75)[variant]
    pay = (
        'I guess a hundred, actually my floor is 85k. Salary expectations depend on the posting.',
        'Minimum 90k. Tell them I expect $100,000 a year.',
        'The range I want is $65k to $95k, 65k minimum. Quote $80k to employers.',
        '75 grand a year is the least I want. Salary depends on each posting.',
    )[variant] + ' I can start two weeks from now. I need two weeks of notice.'
    authorization = (
        'US citizen. Eligible to work, no sponsorship.',
        'I have a green card, authorized to work, no sponsorship needed.',
        'I am a US citizen, authorized, no sponsorship.',
        'I hold a work visa. Authorized to work in the US and I will need sponsorship.',
    )[variant] + ' No restrictive agreements. No clearance and ' + ('I would get one.' if variant % 2 == 0 else 'I would not get one.')
    address = f'{street}, {location} {zip_code}, United States. Working only in the US.'
    if variant == 0:
        address += f' My website is {website}. No GitHub or portfolio.'
    elif variant == 1:
        address += ' No GitHub or portfolio.'
    elif variant == 2:
        address += f' GitHub is {github}.'
    pace = (5, 15, 8, 20)[variant]
    period = ('day', 'week')[variant % 2]
    recency = (7, 14, 3, 30)[variant]
    search = f'Last {recency} days. {pace} per {period}. No excluded companies. '
    search += 'Cover letters on, direct and warm.' if variant % 2 == 0 else 'No cover letters.'
    eeo = ('Decline all EEO questions.' if variant % 2 == 0 else 'Skip EEO, leave it blank.')
    eeo += ' No references.'
    replies = {
        'target_roles': role, 'locations.tiers': where, 'skills': experience, 'pay.minimum_annual_usd': pay,
        'work_authorization.status': authorization, 'street_address': address, 'posting_age': search, 'eeo_gender': eeo,
    }
    truth = {
        'legal_name': full_name, 'email': email, 'phone': phone, 'street_address': street, 'city': city,
        'state': state, 'postal_code': zip_code, 'country': 'United States', 'location': location,
        'work_countries': 'United States', 'linkedin_url': linkedin, 'website': website,
        'phone_country': 'United States', 'phone_country_code': '+1',
        'display_name': full_name, 'current_start': f'June {2027 - years}', 'current_duties': job.result,
        'company_history_tags': ['applied_before'],
        'current_company': employer, 'current_title': job.role, 'previous_company': previous,
        'previous_title': job.previous, 'previous_start': start, 'previous_end': end,
        'previous_duties': 'Documented procedures and trained peers.', 'school': school,
        'credential': degree, 'major': job.major, 'school_dates': dates,
        'degree.held': 'associate' if variant == 2 else 'bachelor',
        'skills': [*job.skills, job.extra], 'domains': [job.domain],
        'years.experience': years, 'years.stretch': (3, 2, 1, 2)[variant],
        'management_experience': ('none', 'managed_1_4', 'none', 'managed_5_plus')[variant],
        'target_roles': wanted, 'levels.keep': levels,
        'employment_types': ['full_time', 'part_time'] if variant == 1 else ['full_time'],
        'locations.tiers': tiers, 'work_modes': (['hybrid', 'on_site', 'remote'], ['on_site'], ['on_site'], ['remote'])[variant],
        'travel.cut_above': 't11_25', 'travel.rank_lower_above': 't0_10',
        'pay.minimum_annual_usd': floor * 1000, 'salary_depends': variant in (0, 3),
        'start_date': (date.today() + timedelta(days=14)).isoformat(), 'notice_period': '2 weeks',
        'willing_to_relocate': not variant % 2, 'has_restrictive_agreement': False,
        'work_authorization.status': ('us_citizen', 'us_permanent_resident', 'us_citizen', 'work_visa_holder')[variant],
        'work_authorization.needs_sponsorship': variant == 3, 'authorized': True,
        'clearance.held': 'none', 'clearance.will_obtain': not variant % 2,
        'posting_age': f'd{recency}', 'picks': pace, 'period': period, 'cover_letters': not variant % 2,
        'skip': ['declined', 'applied'],
    }
    omitted = {'reference'}
    if variant >= 2:
        truth.update(github_url=github, portfolio_url=portfolio)
    else:
        omitted.update({'github_url', 'portfolio_url'})
    if variant in (1, 2):
        truth['salary_expectation'] = 100000 if variant == 1 else 80000
    else:
        omitted.add('salary_expectation')
    if not variant % 2:
        truth.update({'eeo_' + key: 'Decline to answer' for key in EEO})
        truth['cover_letter_voice'] = 'direct and warm'
    else:
        omitted.update('eeo_' + key for key in EEO)

    followups = {}
    for text, keys in (
        (role, 'target_roles levels.keep employment_types'),
        (where, 'locations.tiers work_modes travel.cut_above travel.rank_lower_above willing_to_relocate'),
        (experience, 'management_experience skills years.stretch'),
        (pay, 'pay.minimum_annual_usd salary_depends salary_expectation notice_period start_date'),
        (authorization, 'work_authorization.status work_authorization.needs_sponsorship authorized clearance.held clearance.will_obtain has_restrictive_agreement'),
        (address, 'street_address city state country postal_code github_url portfolio_url website work_countries location'),
        (search, 'posting_age period picks cover_letters cover_letter_voice'),
        (eeo, 'reference ' + ' '.join('eeo_' + key for key in EEO)),
    ):
        followups.update(dict.fromkeys(keys.split(), text))
    followups.update(legal_name=full_name, phone=phone, email=email, phone_country='United States',
                     phone_country_code='+1', linkedin_url=linkedin, domains=job.domain,
                     **{'years.experience': f'{years} years'})
    for line, keys in (
        (f'{job.role} at {employer} since June {2027 - years}. {job.result}.',
         'current_company current_title current_start current_duties'),
        (f'{job.previous} at {previous}, {start} to {end}. Documented procedures and trained peers.',
         'previous_company previous_title previous_start previous_end previous_duties'),
        (f'{degree} in {job.major} at {school}, {dates}.', 'school major credential school_dates degree.held'),
    ):
        followups.update(dict.fromkeys(keys.split(), line))
    # Force a genuine clarification on some sessions. The model never sees the missing answer in round one.
    if name in ('analyst', 'translator'):
        replies['street_address'] = address.replace(zip_code, '')
    if name in ('teacher', 'mechanic'):
        replies['posting_age'] = search.replace(f'{pace} per {period}. ', '')
    if name == 'mechanic':
        replies['locations.tiers'] = where.split(' I prefer')[0]
    return Persona(name, resume, replies, followups, truth, omitted, job)


def dictated(person):
    """Same facts, rougher phrasing and a less regular résumé layout."""
    index = list(CAREERS).index(person.name)
    roles = ' and '.join(person.truth['target_roles'])
    extra = person.career.extra
    replies = person.replies
    replies['target_roles'] = (
        f'yeah so I mean {roles} full time only associate level',
        f'I want {roles} mid to senior level ideally full time but part time works too',
        f'lets do {roles} only full time associate',
        f'well I was thinking contracts no actually full time only {roles} mid to senior level',
    )[index % 4]
    replies['skills'] = (
        f'oh right I forgot {extra} I have two years but listings that want four to five are fine never managed',
        f'well I supervised a team of three direct reports oh and I use {extra} stretch by two years',
        f'my limit is seven years required add {extra} too no reports',
        f'did I mention {extra} I managed a team of eight and I could go two more years above my actual',
    )[index % 4]
    if index % 4 == 0:
        replies['locations.tiers'] = ('chicago first remote us second san francisco and new york tied after those '
                                      'hybrid on site all okay I can move travel ideally ten percent max twenty five percent')
        replies['pay.minimum_annual_usd'] = ('oh um ninety no make that eighty five thousand minimum '
                                             'what we tell them depends on the posting I need two weeks notice '
                                             'and can start two weeks from now')
    for key in ('locations.tiers', 'work_authorization.status', 'posting_age', 'pay.minimum_annual_usd'):
        replies[key] = replies[key].lower().replace(',', '').replace('.', '')
    person.resume = person.resume.replace(' | ', '\n' if index % 2 else '    ')
    return person


def tap_script(name):
    """Script user choices independently of the scoring key and extracted résumé fields."""
    job = CAREERS[name]
    index = list(CAREERS).index(name)
    variant = index % 4
    targets = [job.role]
    if name == 'implementation':
        targets = ['Implementation', 'Onboarding', 'Forward Deployed Engineer', 'Technical Consultant']
    places, modes = (
        (['chicago_il', 'remote_us', 'san_francisco_bay_area', 'new_york_ny'], ['remote', 'hybrid', 'on_site']),
        (['boston_ma'], ['on_site']),
        (['denver_co', 'seattle_wa'], ['on_site']),
        (['remote_us'], ['remote']),
    )[variant]
    city, region, postal = (
        ('Chicago', 'IL', '60601'), ('Boston', 'MA', '02110'),
        ('Denver', 'CO', '80202'), ('Seattle', 'WA', '98101'),
    )[variant]
    quote = (None, 100_000, 80_000, None)[variant]
    status = ('us_citizen', 'us_permanent_resident', 'us_citizen', 'work_visa_holder')[variant]
    disclosure = 'Decline to answer' if variant % 2 == 0 else None
    screens = [
        {'target_roles': targets},
        {'levels.keep': ['mid_senior_level' if variant % 2 else 'associate']},
        {'employment_types': ['full_time', 'part_time'] if variant == 1 else ['full_time']},
        {'locations.tiers': [[place] for place in places], 'work_modes': modes},
        {'willing_to_relocate': variant in (0, 2)},
        {'travel.cut_above': 't11_25', 'travel.rank_lower_above': 't11_25'},
        {'pay.minimum_annual_usd': (85_000, 90_000, 65_000, 75_000)[variant]},
        {'salary_expectation': quote, 'salary_depends': quote is None},
        {'start_date': (date.today() + timedelta(weeks=2)).isoformat(), 'notice_period': '2 weeks'},
        {'work_authorization.status': status, 'authorized': None if variant == 3 else True},
        *([{'authorized': True}] if variant == 3 else []),
        {'work_authorization.needs_sponsorship': variant == 3},
        {'clearance.held': 'none'},
        {'clearance.will_obtain': variant in (0, 2)},
        {'has_restrictive_agreement': False},
        {'legal_name': f'{name.title()} Example', 'email': f'{name}@example.test', 'phone': f'+1 312-555-01{index:02d}',
         'phone_country': 'United States', 'phone_country_code': '+1'},
        {'city': city, 'street_address': f'{701 + index} Example Street', 'state': region,
         'postal_code': postal, 'country': 'United States', 'work_countries': 'United States'},
        {'years.experience': (2, 4, 6, 8)[variant]},
        {'management_experience': ('none', 'managed_1_4', 'none', 'managed_5_plus')[variant]},
        {'degree.held': 'associate' if variant == 2 else 'bachelor'},
        {'posting_age': ('d7', 'd14', 'd3', 'd30')[variant]},
        {'picks': (5, 15, 8, 20)[variant], 'period': 'week' if variant % 2 else 'day'},
        {'cover_letters': variant in (0, 2)},
        *[{'eeo_' + key: disclosure} for key in EEO],
    ]
    review = {
        'travel.rank_lower_above': 't0_10',
        'skills': [job.extra],
    }
    if variant == 0:
        review['locations.tiers'] = [['chicago_il'], ['remote_us'], ['san_francisco_bay_area', 'new_york_ny']]
        review['website'] = f'https://{name}.example.test'
    if variant == 2:
        review['github_url'] = f'https://github.com/synthetic-{name}'
    if variant in (0, 2):
        review['years.stretch'] = 3 if variant == 0 else 1
        review['cover_letter_voice'] = 'direct and warm'
    return screens, review
