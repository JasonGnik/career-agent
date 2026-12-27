"""Local written answers for questions left open by the profile and writer."""
import re

from .application_judgment import eligibility_question, normalize
from .ats_drafting import outside_applicant_section, residence_conflict
from .ats_education import ashby_education_part
from .claim_checker import sentence_texts
from .deck_writing import narrative_issue, prohibits_writing
from .intake_claims import valid_value
from .posting_guard import clean_posting
from .review_drafts import draft, terms
from .review_examples import examples, role_interest


def logistics(question, profile, job):
    if 'seniority' in question:
        title = profile.get('current_title') or ''
        if 'for this role' in question:
            title = job.get('title') or title
        level = re.search(r'\b(?:entry[ -]level|junior|mid[ -]level|senior|staff|principal|lead)\b', title, re.I)
        if level:
            return draft(level[0], f'Proposed from the title “{title}”. Confirm your level for this role.')
    if re.fullmatch(r'(?:please (?:indicate|provide) )?your current location \(city, state(?:/province)?, '
                    r'(?:and )?country\) where you will be working from in this role\.?', question):
        parts = ('city', 'state', 'country')
        if all(profile.get(k) for k in parts) and not residence_conflict(parts, profile):
            return draft(', '.join(profile[k] for k in parts), 'Confirm that you’ll work from your current home.')
    if re.fullmatch(r'when are you available to start and end (?:the|this) (?:residency|internship|placement)\??',
                    question) and (start := profile.get('start_date')):
        return draft(f'I could start as early as {start}. I’m open to discussing the end date.',
                     'Check your start date and add an end date if you have one.')


def selected_labels(parent, value):
    labels = {o.value: o.label for o in parent.options}
    return [labels.get(v, v) for v in (value if isinstance(value, list) else [value]) if v]


def follow_up(question, parent, value, required, evidence):
    selected = selected_labels(parent, value)
    if not selected:
        return
    context = normalize(parent.label)
    if re.search(r'\b(?:hear|learn|find|source)\b', context) and re.search(
            r'\b(?:details?|specify|elaborate|selected above)\b', question):
        if (re.search(r'if you selected (?:a )?referral or other\b.*otherwise (?:type|enter) ["“]?n/a', question)
                and not any(re.search(r'\b(?:referral|other)\b', normalize(option)) for option in selected)):
            return draft('N/A', 'The source above is neither a referral nor Other.')
        boards = []
        for option in selected:
            if 'job board' in normalize(option) and 'linkedin' not in normalize(option):
                boards.append('Indeed')
            elif 'linkedin' in normalize(option):
                boards.append('LinkedIn job posting')
            elif 'career' in normalize(option):
                boards.append('Company careers page')
            else:
                boards.append(option.split(' – ')[0])
        return draft(', '.join(boards), 'Check the source against your selection above.')
    if re.match(r'if (?:yes|so|no)\b', question):
        applies = 'no' if question.startswith('if no') else 'yes'
        if not normalize(selected[0]).startswith(applies):
            if required:
                return draft('N/A', 'The preceding answer makes this question inapplicable.')
        elif applies == 'yes' and re.search(r'\b(?:need|require)\b.*\b(?:visa|sponsor\w*)\b', context):
            return draft('I would need employer sponsorship for a work visa.', 'Check the required visa details.')
        elif applies == 'yes' and re.search(r'\b(?:experience|proficient|worked|used)\b', context):
            topic = terms(context)
            work = examples(evidence.get('experience', []))
            text, fact = max(work, key=lambda item: len(topic & terms(item[0])), default=('', None))
            if topic & terms(text):
                return draft(text, 'Check the example against the previous answer.', [fact])


def product_improvement(question, job, work):
    if not re.search(r'\b(?:improve|change)\b', question) or not re.search(
            r'\b(?:our (?:products?|approach)|pick (?:one|a) product)\b', question):
        return
    posting, flagged = clean_posting(job.get('description') or '')
    if flagged:
        return
    name = re.search(r'\b(?:build|develop|offer)(?: and support)? ((?:[A-Z][\w-]* ){0,3}[A-Z][\w-]+)[,.]', posting)
    if not name:
        name = re.search(r'\b(?:own|build|improve) our ((?:[A-Z][\w-]* ){0,3}[A-Z][\w-]+)\b', posting)
    platform = re.search(r'\b([A-Za-z-]{3,24} (?:platform|application|dashboard))\b', posting)
    if not name and not platform:
        return
    product = name[1] if name else f'the {platform[1]}'
    for text, source in work:
        first = next(sentence_texts(text), '')
        if terms(first) & {'ticket', 'dashboard', 'tracking', 'issue'}:
            return draft(f'I’d try a “what changed since my last visit” view in {product}. {first} '
                         'I’d show the changes that need a decision first. I’d ask returning users to '
                         'find the next thing they need to do and compare both how long it takes and '
                         'how often they miss something important.',
                         'Check the proposed change against the product today.', [source])


ACCOMPLISHMENT = re.compile(r'\b(?:exceptional (?:thing|work)|accomplishment|proudest achievement)\b', re.I)


def story(question, job, work, rows):
    if re.fullmatch(r'have you (?:integrated|incorporated) ai tools into your (?:daily )?workflows?\s*\??', question):
        for text, source in work:
            if re.search(r'\b(?:trained|built|used|implemented|developed)\b.*\b(?:ai|llm|copilot|chatgpt)\b', text, re.I):
                return draft(next(sentence_texts(text)), 'Check how often you use AI in your work.', [source])
        return
    if re.search(r'\b(?:idea to launch|from inception to launch|end.to.end product)\b', question):
        for text, fact in work:
            if not re.match(r'I (?:built|created|designed)\b', text):
                continue
            role = fact['key'].removesuffix('.bullet')
            if not role.startswith('experience.') or role == fact['key']:
                continue
            related = [(other, source) for other, source in work if source['key'] == fact['key']]
            if not any(r['key'] == role + '.title' and 'founder' in normalize(r['value']) for r in rows):
                continue
            for outcome, source in related:
                if re.match(r'I (?:grew|launched)\b', outcome) and re.search(r'\d', outcome):
                    return draft(f'{text} {next(sentence_texts(outcome))}',
                                 'Check that the launch and outcome are for the same product.', [fact, source])
    if idea := product_improvement(question, job, work):
        return idea
    focus = terms(question.split('?')[0]) - {
        'organization', 'team', 'capacity', 'level', 'hand', 'specific', 'working', 'system', 'integration',
        'detail', 'briefly', 'provide', 'example', 'project', 'management', 'below', 'short', 'direct'}
    if 'project management' in question and 'tool' not in question:
        focus.add('management')
    role = terms(job.get('title') or '')
    topics = terms(job.get('description') or '')
    if 'agent' in focus:
        work = [item for item in work if 'agent' in terms(item[0]) and (
            'built' not in focus or re.search(r'\b(?:built|created|trained|implemented|developed)\b', item[0], re.I))]
    if 'agentic' in focus or 'eval' in focus:
        focus.update({'agent', 'ai'})
    if 'atlassian' in focus:
        focus.update({'jira', 'confluence'})
    if 'submittals' in question or 'contractors' in question:
        focus.update({'vendor', 'contractor', 'contract'})
    if 'matter to you' in question or 'customer facing' in question:
        focus.update({'clinical', 'hospital', 'customer', 'client', 'staff'})
    if 'disliked' in question or 'least like' in question:
        current = {r['key'].removesuffix('.end') for r in rows if r['key'].endswith('.end')
                   and normalize(r['value']) in ('present', 'current', 'now', 'ongoing')}
        latest = [item for item in work if item[1]['key'].removesuffix('.bullet') in current]
        work = latest or work

    related = {
        'agency': ({'marketing', 'campaign'}, 'My marketing experience is in-house.'),
        'fundraising': ({'marketing', 'campaign'}, 'I’m new to nonprofit fundraising. My closest work is in outreach.'),
        'atlassian': ({'ticket'}, 'I’d need to learn the Atlassian tools. I do have experience managing tickets.'),
        'aws': ({'python', 'software'}, 'I’d be learning AWS on the job. My hands-on work has been in software development.'),
    }
    adjacent, bridge = next((value for topic, value in related.items() if topic in focus), (set(), ''))

    def rank(item):
        words = terms(item[0])
        return len(focus & words), len(adjacent & words), len(role & words), len(topics & words)

    if ACCOMPLISHMENT.search(question):
        topic = terms(question) - {
            'exceptional', 'achievement', 'accomplishment', 'thing', 'done', 'ever', 'is', 've',
            'proud', 'proudest', 'sentence', 'nobody', 'asked', 'unprompted', 'own', 'initiative'}
        initiative = re.search(r'\b(?:nobody asked|unprompted|own initiative)\b', question)
        for text, fact in sorted(work, key=rank, reverse=True):
            if 'proud' in question:
                text = 'One example comes to mind. ' + next(sentence_texts(text))
            if not topic <= terms(text) or narrative_issue(question, text, [fact['quote']]):
                continue
            if re.search(r'\b(?:reduced|increased|improved|cut|saved|grew|eliminated|resolved)\b', text, re.I):
                reason = ('Confirm that you did this on your own initiative. The example only documents the work.'
                          if initiative else 'Check that this is the accomplishment you want to highlight.')
                return draft(text, reason, [fact])
        if ' or ' not in question:
            return None

    text, fact = max(work, key=rank, default=('', None))
    first = next(sentence_texts(text), '')
    words = terms(text)
    reason = 'Check the example and wording against your experience.'

    def example(value):
        return draft(value, reason, [fact] if first and first in value else [])

    if 'compelling' in question and 'concept of' in question and first:
        topic = re.search(r'\bconcept of ((?:[a-z]+ ){0,3}imagination)(?=[ (.,?!]|$)', question)
        if topic:
            return example(f'What draws me to {topic[1]} is the chance to picture a better way through '
                           'a problem someone has learned to live with, then build something they can try. '
                           f'{text}')

    dataset = re.match(r'which ([a-z-]+) data have you (?:personally )?analy[sz]ed\b', question)
    if dataset and first:
        topic = dataset[1]
        if topic in words:
            return example(text)
        if not any(topic in terms(r['value']) for r in rows if isinstance(r['value'], str)):
            return draft(f'I don’t have any {topic} data analysis to list.',
                         'I didn’t find this type of analysis in your work history. Add any examples I missed.')
    sector = re.search(r'\b(?:in|within) the ([a-z-]+) sector\b', question)
    if sector and first and sector[1] not in words:
        return example(f'The closest example I can share is from outside the {sector[1]} sector. {first}')
    if re.search(r'\bpolic(?:y|ies)\b', question):
        if 'customer' in focus and 'objected' in focus and 'policy' not in words:
            return draft('I don’t have a matching policy exception to share. I’d ask what the policy prevents '
                         'and what the customer needs to accomplish, then look for an option within the existing terms. '
                         'Before agreeing to an exception, I’d ask who could approve it and whether we could offer '
                         'the same terms to another customer in the same situation.',
                         'This is a hypothetical answer. Add a real example if you have one.')
    if 'contractors' in question and 'closeout' in question and 'vendor' in words:
        return example(f'My closest experience is on the vendor side. {text}')
    if ('drawings' in question and 'submittals' in question and words & {'vendor', 'contractor', 'contract'}
            and not words & {'drawing', 'mep', 'architectural'}):
        return example(f'I don’t have an architectural or MEP drawing review to cite. {first} '
                       'For a contractor submittal, I’d check the drawing revision and scope, '
                       'flag conflicts for the design team, and track each open question through approval.')
    if 'matter to you' in question and first and words & {'hospital', 'clinical'}:
        return example(f'{first} When someone needs help, a missed handoff can mean telling their story '
                       f'all over again. At {job["company"]}, I’d like to make it easier for staff to see '
                       'what’s already been done and who’s taking the next step.')
    if 'customer facing' in question and first:
        return example(f'{first} What excites me is being able to ask a customer to show me where '
                       'they got stuck and then go back to that same person to see if the fix helped.')
    if 'agent' in focus and 'agent' in words:
        if 'reverse' in focus:
            return example(f'{first} If I did it again, I’d start by collecting the cases where two people '
                           'disagree on the right answer. Those are the ones I’d want the agent to flag for review.')
        if 'framework' in focus and 'production' in focus and not words & {'framework', 'library', 'production'}:
            return example(f'I don’t have a production framework to name. {first}')
        if 'shipped' in focus and 'production' in focus and 'production' not in words:
            return example(f'{first} That’s the closest example I can give. I can’t claim a production rollout.')
    if 'disliked' in question or 'least like' in question:
        if {'record', 'email', 'campaign'} <= words:
            reflection = ('I liked making it easier for the team to reach the right people. '
                          'The frustrating part was how much cleanup stood between them and a simple email campaign.')
        else:
            reflection = ('I liked solving a concrete problem for people. The part I enjoy least is repetitive work '
                          'that takes time away from that problem.')
        return example((f'{first} {reflection} At {job["company"]}, I’d like to help the team spot what’s '
                        'holding a project up and get the right people together to fix it.').strip())
    if 'security product' in question:
        if words & {'security', 'soc', 'mdr'}:
            return example(text)
        return example('I haven’t worked closely enough with a SOC product to give a first-hand review. '
                       'I’d start with the alert queue. Grouping repeated alerts can save an analyst time, '
                       'but it can also hide the one event that matters. I’d show what changed since the '
                       'last alert and let the analyst open the original events side by side.')
    if 'voice' in focus or 'speech' in focus:
        if words & {'voice', 'speech'}:
            return example(text)
        if 'shipped' in question:
            return example('I haven’t shipped a voice system. I’d test one by replaying conversations '
                           'where callers pause mid-sentence. I’d measure how often the system interrupts '
                           'and how long callers wait for a reply, then listen to the worst cases.')
    if 'eval' in focus and first:
        if words & {'eval', 'evaluation', 'dataset'}:
            return example(text)
        return example(f'{first} I don’t have a case to share '
                       'where I owned the evaluation dataset and changed production based on the results. '
                       'To test that work, I’d set aside a mix of routine and ambiguous cases, '
                       'have someone label them by hand, and track which mistakes would change a decision. '
                       'I’d send those cases for review before letting the model act on its own.')
    if 'agentic' in focus and 'agent' in words:
        boundary = ('I’d let it propose a group for each record, but I’d want someone to check the list '
                    'before sending any emails.' if 'record' in words else
                    'I’d let it propose an action and ask for approval before making a change.')
        return example(f'{first} I don’t have a first-hand example of the agent acting on its own '
                       f'or feedback from users about those decisions. {boundary} '
                       'The feedback I’d want most is which mistakes users keep '
                       'correcting, so I could turn those cases into tests.')
    if re.search(r'\b(?:proficiency|experience level)\b', question):
        matched = [r for r in rows if r['key'].startswith('skills.') and terms(r['value'])
                   and terms(r['value']) <= focus]
        return draft('Intermediate' if matched or focus & words else 'Beginner', reason, matched)
    if re.search(r'\b(?:experience|familiar|worked with|have you used)\b', question):
        if first and focus & words:
            if 'mcp' in focus & words and 'claude' in focus - words:
                return example(f'I’ve used MCP with other tools. {first} I’d need to get up to speed on Claude.')
            return example(first)
        for row in rows:
            if row['key'].startswith('skills.') and terms(row['value']) and terms(row['value']) <= focus:
                return draft(f'I’ve worked with {row["value"]}.', reason, [row])
        if adjacent & words:
            if len(bridge) + 1 + len(text) > 255:
                for sentence in sentence_texts(text):
                    if adjacent & terms(sentence) and len(bridge) + 1 + len(sentence) <= 255:
                        return draft(f'{bridge} {sentence}', reason, [fact])
            return example(f'{bridge} {text if "ticket" in words else first}')
        return None
    if first and re.search(r'\b(?:describe|tell|share|built|project|additional|anything else|sets you apart)\b', question):
        return example(text)
    if first and re.search(r'\b(?:interest|interested|join|why)\b', question):
        if value := role_interest(job, text):
            return example(value)


def eligibility_draft(field, question, job):
    if (not field.required or field.type not in ('text', 'textarea')
            or prohibits_writing(job.get('description') or '', [field.label, field.description])):
        return
    if re.match(r'do you require (?:any )?reasonable accommodations for (?:your |the )?interviews?\b', question):
        return draft('Could you share the interview format and timing so I can confirm whether I’ll need accommodations?',
                     'Add any specific interview arrangements you need.')
    topics = (
        (r'certification|pmp|credentials?', 'the certification requirements'),
        (r'citizen|nationality', 'the citizenship requirements'),
        (r'clearance|top secret|ts/sci', 'the clearance requirements'),
        (r'visa|sponsor|immigration', 'visa sponsorship'),
        (r'authori[sz]|right to work|work permit', 'work authorization'),
        (r'licen[cs]', 'the licensing requirements'),
    )
    for pattern, topic in topics:
        if re.search(pattern, question):
            return draft(f'Could we discuss {topic} for this role?',
                         'Your profile doesn’t answer this question. This draft asks to discuss it with the employer.')


def written_drafts(form, job, answers, candidate, *, before_writing=False):
    if not candidate or job.get('posting_flag'):
        return {}
    profile, _, evidence = candidate
    if not profile.get('answer_preferences', {}).get('draft_unverified', True):
        return {}
    result = {}
    filled = {f.alternative_group for f in form.fields if f.alternative_group and answers[f.id].get('value')}
    work = None
    previous = None
    for field in form.fields:
        if field.type == 'hidden':
            continue
        parent, previous = previous, field
        answer = answers[field.id]
        if (answer.get('value') or answer.get('source') in ('job_answer', 'letter preference') or field.options or field.file_upload
                or field.type not in ('text', 'textarea', 'number') or field.alternative_group in filled
                or outside_applicant_section(field) or ashby_education_part(field) or field.survey
                or clean_posting(field.label + ' ' + field.description)[1]):
            continue
        if eligibility_question(field):
            if before_writing:
                continue
            proposal = eligibility_draft(field, normalize(field.label), job)
            if proposal and valid_value(field, proposal.value):
                result[field.id] = proposal.model_dump()
                if field.alternative_group:
                    filled.add(field.alternative_group)
            continue
        q = normalize(field.label)
        if re.search(r'\b(?:postal code|post ?code|zip(?: code)?|(?:start|end|graduation) (?:date )?(?:month|year))\b', q):
            continue
        proposed = logistics(q, profile, job) if not before_writing and field.type != 'number' else None
        if not proposed and parent and parent.section == field.section:
            proposed = follow_up(q, parent, result.get(parent.id, answers[parent.id]).get('value'),
                                 field.required, evidence)
        if not proposed:
            if before_writing and not (field.required and ACCOMPLISHMENT.search(q)):
                continue
            if q.startswith('if ') and not field.required:
                continue
            if field.type == 'number':
                continue
            elif prohibits_writing(job.get('description') or '', [field.label, field.description]):
                continue
            else:
                if work is None:
                    work = list(examples(evidence.get('experience', [])))
                available = work
                if not field.required:
                    used = {row['id'] for a in result.values() for row in a['evidence'] if 'id' in row}
                    available = [item for item in work if item[1]['id'] not in used]
                proposed = story(q, job, available, evidence.get('rule_rows', []))
                if before_writing and proposed and (len(proposed.evidence) != 1 or
                        normalize(proposed.value.removeprefix('I ')) != normalize(proposed.evidence[0].get('quote', ''))):
                    continue
        if proposed and valid_value(field, proposed.value):
            result[field.id] = proposed.model_dump()
            if field.alternative_group:
                filled.add(field.alternative_group)
    return result


def writing_sample(job, candidate):
    """A short original memo, separate from an academic paper or published work."""
    company = job['company']
    work = examples(candidate[2].get('experience', []))
    focus = terms(job.get('title') or '') | terms(job.get('description') or '')
    ai = 'ai' in focus or 'agent' in focus
    if ai:
        focus = {'record', 'agent', 'customer', 'ai'}
    example, _ = max(work, key=lambda item: len(terms(item[0]) & focus), default=('', None))
    opening = next(sentence_texts(example), '')
    if ai:
        return (
            f'When should an AI agent ask for approval?\n\nA proposal for {company}\n\n'
            'An agent that prepares a list and an agent that sends a message to everyone on it need '
            'different permissions. A bad list can be corrected. A message sent to the wrong person '
            'can expose private information before anyone notices the mistake.\n\n'
            f'{opening} Consider a mailing list built from customer records. I’d give the agent read '
            'access to just the fields it needs, have it propose changes in a separate copy, and '
            'show the reviewer exactly who would be added or removed. Sending would require a separate '
            'decision by someone authorized to contact those customers.\n\n'
            'The test is what happens when the agent gets a record wrong. Can the reviewer see which '
            'source led to the decision? Can they fix it before anyone receives a message? If either '
            'answer is no, I’d keep the agent in draft mode.'
        )
    return (f'Making handoffs easier at {company}\n\n'
            f'{opening} One question I’d ask at the start of a project is who has to use the result. '
            'I’d ask that person to walk me through a recent example, including what went wrong.\n\n'
            'Before handing over the work, I’d replay that example together. If the same problem still '
            'takes a phone call to resolve, we have a concrete place to start improving the process.')


def work_sample(job, candidate):
    focus = terms(job.get('title') or '') | terms(job.get('description') or '')
    work = examples(candidate[2].get('experience', []))
    ranked = sorted(work, key=lambda item: len(focus & terms(item[0])), reverse=True)
    excerpts = list(dict.fromkeys(next(sentence_texts(text), '') for text, _ in ranked))
    if excerpts:
        return '\n\n'.join(['Selected projects', *excerpts[:3]])
