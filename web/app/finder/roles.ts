import { roleCatalog } from './role-catalog';

function normalize(text: string) {
  return text.toLowerCase().replace(/\./g, '').replace(/[-/,\s]+/g, ' ').trim();
}

const levels = new Map(Object.entries({
  sr: 'Senior', senior: 'Senior', jr: 'Junior', junior: 'Junior', lead: 'Lead',
  staff: 'Staff', principal: 'Principal', associate: 'Associate', 'entry level': 'Entry Level',
}));

function levelPrefix(name: string) {
  return name.startsWith('entry level') ? 'entry level' : name.split(' ')[0];
}

function indexRole([title, ...aliases]: string[]) {
  return {title, name: normalize(title), aliases: aliases.map(normalize)};
}

const catalog = roleCatalog.map(indexRole);

function rank({name, aliases}: ReturnType<typeof indexRole>, query: string) {
  if (name === query) return 0;
  if (aliases.includes(query)) return 1;
  if (name.startsWith(query)) return 2;
  if (aliases.some(alias => alias.startsWith(query))) return 3;
  if (name.includes(' ' + query)) return 4;
  const words = name.split(' ');
  if (query.split(' ').every(prefix => words.some(word => word.startsWith(prefix)))) return 5;
  if (query.length >= 3 && name.includes(query)) return 6;
}

export function roleSuggestions(choices: string[], selected: string[], input: string) {
  const text = input.trim();
  const query = normalize(text);
  const prefix = levelPrefix(query);
  const level = levels.get(prefix);
  const search = level ? query.slice(prefix.length).trim() : query;
  const seen = new Set(selected.map(normalize));
  const matches = [];
  for (const role of [...catalog, ...choices.map(title => indexRole([title]))]) {
    const qualify = level && !levels.has(levelPrefix(role.name)) && !role.title.includes(' / ')
      && !/^(chief |head of |vice president )| (intern|lead)$/.test(role.name)
      && !(level === 'Staff' && /\b(manager|director)\b/.test(role.name));
    const score = rank(role, qualify ? search : query);
    if (score === undefined) continue;
    const value = qualify ? level + ' ' + role.title : role.title;
    const key = normalize(value);
    if (!key || value.length > 120 || seen.has(key)) continue;
    seen.add(key);
    matches.push({value, score});
  }
  const rows = matches.sort((a, b) => a.score - b.score).slice(0, 6).map(({value}) => ({value, custom: false}));
  if (text && !seen.has(query)) rows.push({value: text, custom: true});
  return rows;
}
