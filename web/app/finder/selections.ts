import type { FinderCriteria } from '../types';

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

export function toggle(values: string[], value: string) {
  return values.some(item => same(item, value)) ? values.filter(item => !same(item, value)) : [...values, value];
}

export function suggestions(choices: string[], selected: string[], input: string) {
  const query = input.trim();
  const available = [...new Set(choices)].filter(value => !selected.some(item => same(item, value)));
  const matches = available.filter(value => value.toLowerCase().includes(query.toLowerCase()));
  matches.sort((a, b) => Number(same(b, query)) - Number(same(a, query)));
  const rows = matches.slice(0, 6).map(value => ({value, custom: false}));
  if (query && ![...selected, ...choices].some(value => same(value, query))) rows.push({value: query, custom: true});
  return rows;
}

export function selectionWarning(s: FinderCriteria, hasProfile: boolean) {
  if (!hasProfile) return 'Upload your resume first. The fit judge needs it.';
  const location = s.workplace.includes('Remote') || (s.workplace.length > 0 && s.cities.length > 0);
  if (!(s.role_categories.length || s.custom_roles.length) || !location)
    return 'Add at least one target role and a location or remote.';
  if (!s.routes.length) return 'Select at least one search route.';
  return '';
}
