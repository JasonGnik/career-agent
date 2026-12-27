import assert from 'node:assert/strict';
import test from 'node:test';
import type { Application } from '../../app/types';
import { trackerRows, type TrackerStatus } from '../../app/tracker/activity';
import { layoutSankey } from '../../app/tracker/sankey';

const outcome = (status: TrackerStatus, interviewed = false) => ({ status, interviewed });

test('chart counts and curved bands agree with all six flows of the Design Studio example', () => {
  const rows = [
    outcome('Applied'), outcome('Applied'), outcome('Applied'), outcome('Rejected'),
    outcome('Interview', true), outcome('Interview', true), outcome('Offer', true), outcome('Rejected', true),
  ];
  const { nodes, bands, current } = layoutSankey(rows, 3);
  assert.deepEqual(current, { Applied: 0, 'No response': 3, Interview: 2, Offer: 1, Rejected: 2, Withdrawn: 0 });
  assert.equal(bands[0].path, 'M 178 58 C 304 58 304 36 430 36 V 114 C 304 114 304 136 178 136 Z');
  assert.deepEqual(bands.map(band => [band.from, band.to, band.count]), [
    ['applied', 'pending', 3], ['applied', 'rejected', 1], ['applied', 'interviewed', 4],
    ['interviewed', 'offer', 1], ['interviewed', 'interviewing', 2], ['interviewed', 'rejectedAfter', 1],
  ]);
  for (const node of nodes) {
    const outgoing = bands.filter(band => band.from === node.id);
    if (outgoing.length) {
      assert.equal(outgoing.reduce((sum, band) => sum + band.count, 0), node.count);
      let edge = node.y;
      for (const band of outgoing) {
        assert.equal(band.startY, edge);
        edge += band.height;
      }
      assert.equal(edge, node.y + node.height);
    }
    const incoming = bands.find(band => band.to === node.id);
    if (incoming) {
      assert.equal(incoming.endY, node.y);
      assert.equal(incoming.height, node.height);
    }
  }
  assert.equal(nodes.find(node => node.id === 'interviewing')?.height, 52);
});

test('empty, single, and all-rejected stacks omit every zero-count node and band', () => {
  const empty = layoutSankey([]);
  assert.deepEqual(empty.nodes, []);
  assert.deepEqual(empty.bands, []);
  const single = layoutSankey([outcome('Applied')]);
  assert.deepEqual(single.nodes.map(node => node.label), ['Applied', 'Recently applied']);
  assert.equal(single.nodes[0].height, single.bands[0].height);
  const rejected = layoutSankey(Array.from({ length: 15 }, () => outcome('Rejected')));
  assert.deepEqual(rejected.bands.map(band => [band.to, band.count]), [['rejected', 15]]);
  assert.equal(rejected.nodes[0].height, rejected.nodes[1].height);
});

test('only the backend no-response count leaves the recent Applied branch and legend', () => {
  const rows = [outcome('Applied'), outcome('Applied'), outcome('Applied'), outcome('Offer')];
  const { nodes, current } = layoutSankey(rows, 1);
  assert.deepEqual(current, { Applied: 2, 'No response': 1, Interview: 0, Offer: 1, Rejected: 0, Withdrawn: 0 });
  assert.deepEqual(nodes.map(node => [node.label, node.count]), [
    ['Applied', 4], ['Recently applied', 2], ['No reply', 1], ['Offer', 1],
  ]);
  assert.equal(layoutSankey(rows).current['No response'], 0);
});

test('direct offers and withdrawals follow the recorded path without adding an interview', () => {
  const result = layoutSankey([outcome('Offer'), outcome('Withdrawn'), outcome('Withdrawn', true)]);
  assert.deepEqual(result.bands.map(band => [band.from, band.to]), [
    ['applied', 'directOffer'], ['applied', 'withdrawn'], ['applied', 'interviewed'],
    ['interviewed', 'withdrawnAfter'],
  ]);
});

test('thin branches stay proportional and inside the plot at either edge', () => {
  const many = Array.from({ length: 1000 }, () => outcome('Applied'));
  const { nodes, bands } = layoutSankey([
    ...many, outcome('Rejected'), outcome('Withdrawn'), outcome('Offer'), outcome('Interview'),
    outcome('Withdrawn', true), outcome('Offer', true), outcome('Rejected', true),
  ], 1);
  for (const node of nodes) {
    assert.ok(node.y >= 0 && node.y + node.height <= 330);
    assert.ok(Math.abs(node.height - node.count * 208 / 1007) < 1e-8);
    assert.ok(node.count > 0);
  }
  for (const band of bands) assert.doesNotMatch(band.path, /NaN|Infinity/);
});

function application(id: string, status: string, history: string[] = []): Application {
  return { id, job_id: id, job: { title: 'Engineer', company: 'Sample Co' }, version: 1, status,
    events: history.map((item, i) => ({
      id: `${id}-${i}`, status: item, occurred_at: `2026-11-${10 + i}T12:00:00Z`,
      origin: item === 'prepared' ? 'preparation' : 'user_report',
    })),
  };
}

test('preparations, approvals, uncertain attempts and withdrawals before submission stay out of Applied', () => {
  const rows = trackerRows(['needs_input', 'prepared', 'dry_run_filled', 'skipped', 'review', 'rejected_by_user', 'needs_you', 'unsupported', 'submission_unconfirmed', 'approved', 'submission_uncertain', 'withdrawn'].map(status =>
    application(status, status, ['prepared', status])));
  assert.deepEqual(rows, []);
});

test('events supply date, source and latest outcome; repeated interviews count once', () => {
  const confirmed = application('browser', 'submitted', ['prepared', 'submitted']);
  confirmed.events[1].origin = 'browser_confirmation';
  confirmed.events[1].evidence = { kind: 'browser_confirmation', text: 'Received', url: 'https://example.test/receipt' };
  const rows = trackerRows([
    confirmed, application('later', 'submitted', ['submitted', 'interview', 'interview', 'rejected']),
    application('accepted', 'accepted', ['submitted', 'offer', 'accepted']),
    application('legacy', 'submitted'),
  ]);
  assert.deepEqual(rows.map(row => [row.id, row.label, row.interviewed, row.source]), [
    ['later', 'Rejected', true, 'Manual'], ['accepted', 'Offer accepted', false, 'Manual'],
    ['browser', 'Applied', false, 'Browser'], ['legacy', 'Applied', false, 'Unknown'],
  ]);
  assert.equal(rows[0].date, '2026-11-13T12:00:00Z');
  assert.equal(rows[2].sourceUrl, 'https://example.test/receipt');
  assert.equal(rows[3].date, null);
});

test('only post-submission withdrawals appear and a saved status can supply a missing outcome event', () => {
  const after = application('after', 'withdrawn', ['submitted', 'interview', 'withdrawn']);
  const withoutEvent = application('state-only', 'rejected', ['submitted']);
  const result = trackerRows([after, withoutEvent]);
  assert.deepEqual(result.map(row => [row.status, row.source]), [['Withdrawn', 'Manual'], ['Rejected', 'Unknown']]);
  assert.equal(result[0].interviewed, true);
});

test('source labels identify the recorded mail provider when available', () => {
  const mail = application('mail', 'interview', ['interview']);
  mail.events[0].origin = 'email';
  assert.equal(trackerRows([mail])[0].source, 'Unknown');
  mail.events[0].evidence = { kind: 'gmail', text: 'Invitation to interview' };
  assert.equal(trackerRows([mail])[0].source, 'Gmail');
});

test('Gmail confirmations and views stay in Applied without hiding later outcomes', () => {
  const mail = application('mail', 'submitted', ['submitted']);
  const event = mail.events[0];
  for (const [classification, label] of [['confirmation', 'Confirmed'], ['application_viewed', 'Viewed']]) {
    event.evidence = { kind: 'gmail', classification };
    const [row] = trackerRows([mail]);
    assert.equal(row.status, 'Applied');
    assert.equal(row.label, label);
  }
  mail.status = event.status = 'interview';
  assert.equal(trackerRows([mail])[0].label, 'Interview');
});

test('No reply starts at 21 days and clears with an outcome', () => {
  const pending = application('past', 'submitted');
  pending.submitted_at = new Date(Date.now() - 20 * 86400000).toISOString();
  assert.equal(trackerRows([pending])[0].label, 'Applied');
  pending.submitted_at = new Date(Date.now() - 21 * 86400000).toISOString();
  assert.equal(trackerRows([pending])[0].label, 'No reply');
  pending.status = 'interview';
  assert.equal(trackerRows([pending])[0].label, 'Interview');
});

test('manual acceptance after browser confirmation uses the latest source and no stale receipt', () => {
  const job = application('later', 'accepted', ['submitted', 'offer', 'accepted']);
  job.events[0].origin = 'browser_confirmation';
  job.events[0].evidence = { kind: 'browser_confirmation', text: 'Received', url: 'https://example.test/receipt' };
  const rows = trackerRows([job]);
  assert.deepEqual(rows.map(row => [row.label, row.source, row.sourceUrl, row.date]),
    [['Offer accepted', 'Manual', undefined, job.events[2].occurred_at]]);
});
