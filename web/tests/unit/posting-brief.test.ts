import assert from 'node:assert/strict';
import { test } from 'node:test';
import { postingBrief } from '../../app/apply/posting-sections';

function brief(company: string, description: string) {
  return postingBrief({company, description, title: 'Solutions Engineer', location: 'Remote', url: ''})
    .map(({heading, blocks}) => [heading, ...blocks.flatMap(block => block.kind === 'paragraph' ? [block.text] : block.items)]);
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
    ['Requirements', 'Experience designing integrations.'],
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
    ['Requirements', 'Have experience building data tools.'],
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
    ['Requirements', 'Experience configuring production systems.'],
  ]);
});

test('cuts a pay-parity introduction before the salary range on the next line', () => {
  assert.deepEqual(brief('Example', `About you

Proficiency in Python and data analysis

Example strives to ensure pay parity across the organization and discuss compensation transparently. The expected annual base salary range is below.
Annual base salary range
$190,000–$230,000 USD`), [['Requirements', 'Proficiency in Python and data analysis']]);
});

test('keeps candidate criteria and ends the brief before application advice and benefits', () => {
  assert.deepEqual(brief('Example', `Role Requirements:

Experience in customer success.
You Should Apply If:

You can explain complex workflows clearly.
Why you shouldn’t apply:

You prefer managing a larger book of business.

We offer a generous holiday allowance.`), [
    ['Requirements', 'Experience in customer success.', 'You can explain complex workflows clearly.'],
  ]);
});

test('ends a requirements list before explicit bonus skills', () => {
  assert.deepEqual(brief('Example', `Requirements

* Experience with Python.
* *Bonus:* Familiarity with frontend frameworks.`), [['Requirements', 'Experience with Python.']]);
});
