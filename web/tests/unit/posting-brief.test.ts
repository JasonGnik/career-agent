import assert from 'node:assert/strict';
import { test } from 'node:test';
import { postingBrief, type PostingBlock } from '../../app/apply/posting-sections';

function text(blocks: PostingBlock[]) {
  return blocks.flatMap(block => block.kind === 'paragraph' ? [block.text] : block.items);
}

function brief(company: string, description: string) {
  return postingBrief({company, description, title: 'Solutions Engineer', location: 'Remote', url: ''})
    .map(section => 'groups' in section
      ? [section.heading, ...section.groups.map(group => [group.heading, ...text(group.blocks)])]
      : [section.heading, ...text(section.blocks)]);
}

test('reads role and qualification headings split by the posting export', () => {
  assert.deepEqual(brief('Example', `*Why You'll Love This Role*

Help partners solve data challenges.

*
As An Active Member Of Our Team, You Will…*

*

Lead technical discovery.

*If You’ve Got It - We Want It*

*

Experience designing integrations.

*Preferred qualifications*

* Cloud certifications.`), [
    ['What the job expects', 'Help partners solve data challenges.', 'Lead technical discovery.'],
    ['Requirements', ['Required', 'Experience designing integrations.'], ['Nice to have', 'Cloud certifications.']],
  ]);
});

test('reads a company heading that uses the short company name and a candidate criteria heading', () => {
  assert.deepEqual(brief('Example AI', `-----
About Example
-----

We build tools for data analysis.

About the role
Help customers use them.

We are looking for people who
-----

* Have experience building data tools.

We provide
-----

* Health insurance.`), [
    ['What the company does', 'We build tools for data analysis.'],
    ['What the job expects', 'Help customers use them.'],
    ['Requirements', ['Required', 'Have experience building data tools.']],
  ]);
});

test('reads a standalone desired experience section and stops before company pay and benefits', () => {
  assert.deepEqual(brief('Example', `*Role Summary*

Build tools for customers.

*Core Responsibilities*

* Configure demonstrations.

*Desired Experience*

* Experience configuring production systems.

Compensation at Example varies by location.

Example offers a suite of benefits.`), [
    ['What the job expects', 'Build tools for customers.', 'Configure demonstrations.'],
    ['Requirements', ['Nice to have', 'Experience configuring production systems.']],
  ]);
});

test('cuts a pay-parity introduction before the salary range on the next line', () => {
  assert.deepEqual(brief('Example', `About you

Proficiency in Python and data analysis

Example strives to ensure pay parity across the organization and discuss compensation transparently. The expected annual base salary range is below.
Annual base salary range
$190,000–$230,000 USD`), [['Requirements', ['Required', 'Proficiency in Python and data analysis']]]);
});

test('keeps candidate criteria and ends the brief before application advice and benefits', () => {
  assert.deepEqual(brief('Example', `Role Requirements:

Experience in customer success.
You Should Apply If:

You can explain complex workflows clearly.
Why you shouldn’t apply:

You prefer managing a larger book of business.

We offer a generous holiday allowance.`), [
    ['Requirements', ['Required', 'Experience in customer success.', 'You can explain complex workflows clearly.']],
  ]);
});

test('renders emphasis as plain text without losing later bullets, footnotes or operators', () => {
  const description = [
    'About the role', 'Join us as a *Sales Engineer*.',
    'Responsibilities', '* *Technical discovery:* Ask customers about their goals.',
    '* **Demos:** Show 2*3 and 4 * 5 in the calculator*.',
  ].join('\n');
  assert.deepEqual(brief('Example', description), [[
    'What the job expects', 'Join us as a Sales Engineer.',
    'Technical discovery: Ask customers about their goals.',
    'Demos: Show 2*3 and 4 * 5 in the calculator*.',
  ]]);
});

test('separates inline preferences and keeps minimums and mixed qualifications', () => {
  assert.deepEqual(brief('Example', `Requirements

* At least 3 years of engineering experience, ideally in SaaS.
* Knowledge of containerization (Docker preferred).
* Working knowledge of REST APIs; SQL is a plus.
* Debugging is a must, experience with observability is a plus.
* Familiarity with IDEs is a major plus.
* *Bonus:* Familiarity with frontend frameworks.
* Ideally some exposure to cloud deployments.
* Ability to troubleshoot integrations.`), [['Requirements',
    ['Required', 'At least 3 years of engineering experience, ideally in SaaS.',
      'Knowledge of containerization (Docker preferred).', 'Working knowledge of REST APIs', 'Debugging is a must',
      'Ability to troubleshoot integrations.'],
    ['Nice to have', 'SQL is a plus.', 'experience with observability is a plus.', 'Familiarity with IDEs is a major plus.',
      'Bonus: Familiarity with frontend frameworks.', 'Ideally some exposure to cloud deployments.'],
  ]]);
});

test('keeps optional skills under the first role and excludes later posting sections', () => {
  assert.deepEqual(brief('Example', `What you’ll bring
* Product management experience.

## Bonus points if you have:
* Experience with SQL.

The position comes with an employee wellness program.

## About the role
Another role at the same employer.

## Nice to have
* Experience building production LLM applications.`), [['What the job expects', 'Another role at the same employer.'],
    ['Requirements', ['Required', 'Product management experience.'], ['Nice to have', 'Experience with SQL.']],
  ]);
});

test('excludes logistics and benefits from preferred skills in plain-text exports', () => {
  assert.deepEqual(brief('Example', `Minimum Qualifications
3 years of project management experience.
Experience with REST APIs.

Preferred Skills
Experience in Java.
Knowledge of SQL.

Job location: New York
Working Environment: Hybrid

We Take Care of You!
* Competitive health benefits.`), [['Requirements',
    ['Required', '3 years of project management experience.\nExperience with REST APIs.'],
    ['Nice to have', 'Experience in Java.\nKnowledge of SQL.'],
  ]]);
});
