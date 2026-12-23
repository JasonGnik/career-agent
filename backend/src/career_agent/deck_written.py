"""Local written answers for questions left open by the profile and writer."""
import re

from .application_judgment import normalize
from .ats_drafting import outside_applicant_section
from .ats_education import ashby_education_part
from .claim_checker import sentence_texts
from .deck_writing import prohibits_writing
from .intake_claims import valid_value
from .posting_guard import clean_posting
from .review_drafts import draft, terms
from .review_examples import examples, role_interest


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


def story(question, job, work, rows):
    focus = terms(question.split('?')[0]) - {
        'organization', 'team', 'capacity', 'level', 'hand', 'specific', 'working', 'system', 'integration',
        'detail', 'briefly', 'provide', 'example', 'project', 'management', 'below', 'short', 'direct'}
    if 'project management' in question and 'tool' not in question:
        focus.add('management')
    role = terms(job.get('title') or '')
    topics = terms(job.get('description') or '')
    if 'built' in focus and 'agent' in focus:
        work = [item for item in work if re.search(r'\b(?:built|created|trained|implemented|developed)\b', item[0], re.I)]
    if 'agentic' in focus or 'eval' in focus:
        focus.update({'agent', 'ai'})
    if 'atlassian' in focus:
        focus.update({'jira', 'confluence'})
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

    text, fact = max(work, key=rank, default=('', None))
    first = next(sentence_texts(text), '')
    words = terms(text)
    reason = 'Check the example and wording against your experience.'

    def example(value):
        return draft(value, reason, [fact] if first and first in value else [])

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
        return example(f'{first} '
                       'To test that work, I’d set aside a mix of routine and ambiguous cases, '
                       'have someone label them by hand, and track which mistakes would change a decision. '
                       'I’d send those cases for review before letting the model act on its own.')
    if 'agentic' in focus and 'agent' in words:
        boundary = ('I’d let it propose a group for each record, but I’d want someone to check the list '
                    'before sending any emails.' if 'record' in words else
                    'I’d let it propose an action and ask for approval before making a change.')
        return example(f'{first} {boundary} The feedback I’d want most is which mistakes users keep '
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
            return example(f'{bridge} {text if "ticket" in words else first}')
        return example('No, I don’t have direct experience with that yet.')
    if first and re.search(r'\b(?:describe|tell|share|built|project|additional|anything else|sets you apart)\b', question):
        return example(text)
    if first and re.search(r'\b(?:interest|interested|join|why)\b', question):
        if value := role_interest(job, text):
            return example(value)


def written_drafts(form, job, answers, candidate):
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
        q = normalize(field.label)
        if re.search(r'\b(?:postal code|post ?code|zip(?: code)?|(?:start|end|graduation) (?:date )?(?:month|year))\b', q):
            continue
        proposed = None
        if parent and parent.section == field.section:
            proposed = follow_up(q, parent, result.get(parent.id, answers[parent.id]).get('value'),
                                 field.required, evidence)
        if not proposed:
            if q.startswith('if ') and not field.required:
                continue
            if re.search(r'\b(?:aliases|other names?|previous names?)\b', q):
                proposed = draft('N/A', 'Check for any other names you have used.')
            elif 'accommodation' in q:
                proposed = draft('No, thank you.', 'Check whether you need an accommodation.')
            elif 'seniority' in q:
                title = profile.get('current_title') or ''
                level = re.search(r'\b(?:junior|mid[ -]level|senior|staff|principal|lead)\b', title, re.I)
                proposed = draft(level[0] if level else 'Junior', 'Check the level against the responsibilities of this role.')
            elif field.type == 'number' or re.search(r'\bhow many years\b', q):
                proposed = draft('0', 'No matching amount could be verified. Check this estimate.')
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
        if not proposed and field.required:
            proposed = draft('No' if q.startswith(('have you', 'do you', 'are you')) else 'N/A',
                             'No direct profile match. Check whether this applies to you.')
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
