import assert from 'node:assert/strict';
import test from 'node:test';
import { roleCatalog } from '../../app/finder/role-catalog';
import { roleSuggestions } from '../../app/finder/roles';
import { addRole } from '../../app/finder/selections';
import { criteria, options } from '../fixtures/finder';

function titles(query: string) {
  return roleSuggestions([], [], query).filter(row => !row.custom).map(row => row.value);
}

test('ambiguous initials offer distinct titles in a predictable order', () => {
  const managers = ['Project Manager', 'Product Manager', 'Program Manager'];
  assert.deepEqual(titles('pr').slice(0, 3), managers);
  assert.deepEqual(titles('P.M.').slice(0, 3), managers);
  assert.deepEqual(titles('tpm').slice(0, 3), ['Technical Program Manager', 'Technical Project Manager', 'Technical Product Manager']);
});

test('short queries and aliases work across professions', () => {
  for (const [query, title] of Object.entries({
    me: 'Mechanical Engineer', ml: 'Machine Learning Engineer', fi: 'Financial Analyst',
    op: 'Operations Manager', ac: 'Account Manager', fde: 'Forward Deployed Engineer',
    csm: 'Customer Success Manager', 'ai imp': 'AI Implementation Engineer', 'proj man': 'Project Manager',
    'proj mgr': 'Project Manager', 'acct': 'Account Manager', 'Technical pm': 'Technical Program Manager',
    'front-end': 'Frontend Engineer', 'sr. pm': 'Senior Project Manager', 'jr swe': 'Junior Software Engineer',
    'staff engineer': 'Staff Engineer', 'entry-level data': 'Entry Level Data Analyst',
    rn: 'Registered Nurse', hrbp: 'HR Business Partner', mech: 'Mechanical Engineer',
    'retail sa': 'Retail Sales Associate', admin: 'Administrative Assistant', 'legal a': 'Legal Assistant',
  })) assert.equal(titles(query)[0], title, query);
});

test('each catalog title ranks first when typed in full', () => {
  for (const [title] of roleCatalog) assert.equal(titles(title)[0], title);
});

test('saved titles remain searchable and selected titles stay out of the results', () => {
  const choices = ['Field Analyst', 'project manager', 'Senior Project Manager'];
  assert.deepEqual(roleSuggestions(choices, [], 'field analyst'), [{value: 'Field Analyst', custom: false}]);
  assert.deepEqual(roleSuggestions(choices, ['field analyst'], 'Field Analyst'), []);
  const rows = roleSuggestions(choices, ['project manager'], 'project');
  assert.ok(!rows.some(row => row.value.toLowerCase() === 'project manager'));
  assert.equal(roleSuggestions(choices, [], 'senior proj').filter(row => row.value === 'Senior Project Manager').length, 1);
  assert.deepEqual(roleSuggestions([], [], ' Bespoke Field Lead '), [{value: 'Bespoke Field Lead', custom: true}]);
});

test('new suggestions use the existing custom role field and presets keep their search groups', () => {
  const presets = Object.keys(options.roles);
  const project = addRole(criteria, titles('pm')[0], presets);
  assert.deepEqual(project.custom_roles, ['Project Manager']);
  assert.ok(project.role_list.includes('Project Manager'));
  const data = addRole(project, titles('data')[0], presets);
  assert.ok(data.role_categories.includes('Data Analyst'));
  assert.deepEqual(data.custom_roles, ['Project Manager']);
});
