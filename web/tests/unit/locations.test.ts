import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { locationChoices, movePlace, placeName } from '../../app/finder/locations';
import { SearchPlan } from '../../app/finder/plan';
import { emptyProgress } from '../../app/finder/progress';
import { criteria, options } from '../fixtures/finder';

const places = options.rule_schema.$defs.place.oneOf;

test('the plan shows only places enabled by the workplace selection', () => {
  function plan(work_modes: string[], tiers: string[][]) {
    const rule_profile = {...criteria.rule_profile, work_modes, locations: {tiers}};
    return renderToStaticMarkup(createElement(SearchPlan, {
      run: null, view: emptyProgress(), criteria: {...criteria, rule_profile}, options, busy: false,
      cleared: 0, async onCleared() {}, error: '', warning: '', searchId: 'default', start() {}, edit() {}, addTarget() {},
    }));
  }
  const tiers = [['city:Madison, WI', 'remote_us']];
  assert.match(plan(['hybrid'], tiers), /Madison, WI · Hybrid/);
  assert.doesNotMatch(plan(['hybrid'], tiers), /city:|Remote/);
  assert.doesNotMatch(plan(['hybrid', 'remote'], [['city:Madison, WI']]), /Remote/);
  assert.doesNotMatch(plan(['remote'], tiers), /Madison/);
  assert.match(plan(['remote'], tiers), /Remote \(US\)/);
});

test('city and remote aliases resolve to existing places while free text keeps the entered name', () => {
  for (const [input, key] of [
    ['NYC', 'new_york_ny'], ['New York, NY', 'new_york_ny'], ['sf', 'san_francisco_bay_area'],
    ['San Francisco, CA', 'san_francisco_bay_area'], ['Austin', 'austin_tx'],
    ['Remote', 'remote_us'], ['Remote (anywhere)', 'remote_worldwide'], [' Montréal, QC ', 'city:Montréal, QC'],
  ]) assert.equal(locationChoices(places, [], input).matches[0].const, key);
  assert.equal(placeName(places, 'city:Montréal, QC'), 'Montréal, QC');
  assert.equal(placeName(places, 'new_york_ny'), 'New York, NY');
  assert.deepEqual(locationChoices(places, [], '...').matches, []);
});

test('case and whitespace variants cannot duplicate a saved place', () => {
  const selected = ['new_york_ny', 'city:Madison, WI', 'remote_us'];
  for (const input of ['nyc', 'New York', ' Madison,  wi ', 'Remote']) {
    const {matches, message} = locationChoices(places, selected, input);
    assert.match(message, /Already selected/);
    assert.ok(matches.every(match => !selected.includes(match.const) && !match.const.startsWith('city:')));
  }
});

test('moving the last place out of a tier preserves the destination and collapses empty tiers', () => {
  const tiers = [['remote_us'], ['city:Madison, WI'], ['new_york_ny']];
  const tied = movePlace(tiers, 'remote_us', 2);
  assert.deepEqual(tied, [['city:Madison, WI'], ['new_york_ny', 'remote_us']]);
  assert.deepEqual(movePlace(tied, 'remote_us', 2), [['city:Madison, WI'], ['new_york_ny'], ['remote_us']]);
  assert.deepEqual(movePlace(tied, 'city:Madison, WI'), [['new_york_ny', 'remote_us']]);
  assert.deepEqual(movePlace([], 'city:Madison, WI', 0), [['city:Madison, WI']]);
});
