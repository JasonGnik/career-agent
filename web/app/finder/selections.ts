import type { FinderCriteria } from '../types';

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

export function toggle(values: string[], value: string) {
  return values.some(item => same(item, value)) ? values.filter(item => !same(item, value)) : [...values, value];
}

export function addRole(s: FinderCriteria, role: string, presets: string[]): FinderCriteria {
  const existing = s.role_list.find(name => same(name, role));
  if (existing) {
    const key = presets.includes(existing) ? 'role_categories' : 'custom_roles';
    return s[key].includes(existing) ? s : {...s, [key]: [...s[key], existing]};
  }
  const key = presets.includes(role) ? 'role_categories' : 'custom_roles';
  return {...s, role_list: [...s.role_list, role], [key]: [...s[key], role]};
}

export function removeRole(s: FinderCriteria, role: string): FinderCriteria {
  const keep = (name: string) => !same(name, role);
  return {...s, role_list: s.role_list.filter(keep), role_categories: s.role_categories.filter(keep),
    custom_roles: s.custom_roles.filter(keep)};
}

export function resetRoles(s: FinderCriteria, presets: string[]): FinderCriteria {
  return {...s, role_list: [...presets], role_categories: [], custom_roles: []};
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
  if (!hasProfile) return 'Upload your resume first.';
  const {families, locations, work_modes} = s.rule_profile;
  const hasPlace = locations.tiers.flat().some(place => place.startsWith('remote_')
    ? work_modes.includes('remote') : work_modes.some(mode => mode !== 'remote'));
  if (!(s.role_categories.length || s.custom_roles.length || families.wanted.length || families.nearby.length))
    return 'Add a target role or a wanted or nearby job family.';
  if (!hasPlace) return 'Choose a location that matches your workplace selection.';
  if (!s.routes.length) return 'Select at least one search route.';
  return '';
}
