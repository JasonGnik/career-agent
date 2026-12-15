import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { ApplyCard } from './card';
import { Posting } from './posting';
import type { Card } from './state';

const job = {
  title: 'Coordinator', company: 'Example', location: 'Remote', url: '',
  overall: 95, decision: 'maybe' as const, match_reason: 'Maybe: Schedule unclear.',
  matched_criteria: ['Remote', 'Planning & logistics'],
  rank_score: 99, rank_reason: 'Old boost', strengths: ['Old strength'], gaps: ['Old gap'],
  required_skills: [{label: 'Old skill', status: 'gap' as const, evidence: '', reason: 'Old assessment'}],
};

function review(job: Card['job']) {
  const card = {finder_id: 1, version: 1, status: 'ready', reason: '', job};
  return renderToStaticMarkup(createElement(ApplyCard, {
    card, live: false, saveDecision: async () => {}, refresh: async () => {},
  }));
}

test('review shows the supplied reason once and lists the matched criteria', () => {
  const html = review(job);
  assert.deepEqual(html.match(/Maybe:/g), ['Maybe:']);
  assert.ok(html.includes(job.match_reason));
  assert.match(html, /<ul[^>]*aria-label="Matched criteria"[^>]*><li>Remote<\/li><li>Planning &amp; logistics<\/li>/);
  assert.match(html, /95<sup>\/100/);
  assert.doesNotMatch(html, /99<sup>|Strong fit|Old /);
});

test('zero and an empty list do not override a Keep decision', () => {
  const keep = {...job, decision: 'keep' as const, match_reason: 'Keep: Title matches.', overall: 0, matched_criteria: []};
  const html = review(keep);
  assert.ok(html.includes(keep.match_reason));
  assert.match(html, />0<sup>\/100/);
  assert.doesNotMatch(html, /Poor fit|Unscored|Old |<ul/);
});

test('full posting omits legacy ranking information', () => {
  const card = {finder_id: 1, version: 1, status: 'ready', reason: '', job};
  const html = renderToStaticMarkup(createElement(Posting, {card}));
  assert.doesNotMatch(html, /Rank score|Old boost|99\/100/);
});

test('criteria alone do not imply a decision', () => {
  const html = review({...job, decision: undefined, match_reason: undefined});
  assert.match(html, /<li>Remote<\/li>/);
  assert.doesNotMatch(html, /Maybe|Keep|Old /);
});
