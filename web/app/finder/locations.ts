import type { RuleOption } from '../types';

const aliases: Record<string, string[]> = {
  new_york_ny: ['nyc', 'new york city'],
  san_francisco_bay_area: ['sf', 'san francisco', 'san francisco ca', 'bay area'],
  remote_us: ['remote', 'us remote'],
  remote_worldwide: ['remote worldwide', 'worldwide remote'],
  anywhere: ['anywhere'],
};

export function placeName(places: RuleOption[], key: string) {
  return places.find(place => place.const === key)?.title ?? key.replace(/^city:/, '');
}

const normalize = (value: string) => value.toLowerCase().replace(/[,()]/g, ' ').trim().replace(/\s+/g, ' ');

export function locationChoices(places: RuleOption[], selected: string[], input: string) {
  const city = input.trim().replace(/\s+/g, ' ');
  const query = normalize(city);
  const names = (place: RuleOption) => [
    normalize(place.title), normalize(place.title.split(',')[0]), ...(aliases[place.const] ?? []),
  ];
  const exact = places.find(place => names(place).includes(query));
  const duplicate = selected.some(key => normalize(placeName(places, key)) === normalize(exact?.title ?? city));
  const matches = places.filter(place => !selected.includes(place.const) && place !== exact &&
    names(place).some(name => name.includes(query))).slice(0, 6);
  if (duplicate) return {matches, message: 'Already selected.'};
  if (city && (!/[\p{L}\p{N}]/u.test(city) || /\p{C}/u.test(city))) return {matches: [], message: 'Enter a city name.'};
  if (exact) matches.unshift(exact);
  else if (city) matches.unshift({const: 'city:' + city, title: city});
  return {matches, message: ''};
}

export function movePlace(tiers: string[][], place: string, destination?: number) {
  const next = tiers.map(tier => tier.filter(key => key !== place));
  if (destination !== undefined) (next[destination] ??= []).push(place);
  return next.filter(tier => tier.length);
}
