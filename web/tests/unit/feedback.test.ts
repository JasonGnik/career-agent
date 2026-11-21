import assert from 'node:assert/strict';
import test from 'node:test';
import { lineHistory, type FeedbackEvent, type UnitChange } from '../../app/review/feedback';

test('line history binds the document and index to the base packet and keeps refusals in order', () => {
  const target = { document: 'cover', index: 1 } as const;
  const change: UnitChange = { ...target, before: 'First.', after: 'Second.', reason: '', verdict: 'accepted',
    fact_ids: [], claims: [], cost_usd: .02 };
  const event: FeedbackEvent = { id: 'a', base_version: 'base', previous_version: 'base', version: 'new',
    target, changes: [change, { ...change, index: 2 }], cost_usd: .04, instruction: 'More technical',
    verdict: 'accepted', scope: 'document', timestamp: '2026-10-01T00:00:00Z' };
  const refused: FeedbackEvent = { ...event, id: 'b', verdict: 'unsupported',
    changes: [{ ...change, after: change.before, verdict: 'unsupported', reason: 'Missing evidence.' }] };
  const history = [refused, event, { ...event, base_version: 'another-base' }];
  assert.deepEqual(lineHistory(history, 'base', target).map(r => [r.event.id, r.change.verdict]),
    [['b', 'unsupported'], ['a', 'accepted']]);
  assert.deepEqual(lineHistory(history, 'base', { document: 'resume', index: 1 }), []);
});

test('the inline editor exposes a labeled input, document scope, and all four keyboard-accessible chips', async () => {
  const { createElement } = await import('react');
  const { renderToStaticMarkup } = await import('react-dom/server');
  const { FeedbackContext, LineEditor, usePacketFeedback } = await import('../../app/review/line-editor');
  const { makePacket } = await import('../fixtures/workspace');
  const { packet } = makePacket('resume', 0);
  const target = { document: 'resume', index: 2 } as const;
  function Editor() {
    const controller = usePacketFeedback(packet, false);
    return createElement(FeedbackContext.Provider, { value: { ...controller, target } }, createElement(LineEditor, target));
  }
  const html = renderToStaticMarkup(createElement(Editor));
  for (const text of ['Shorter', 'More technical', 'More impact', 'Match the posting']) {
    assert.ok(html.includes('type="button">' + text + '</button>'), text);
  }
  assert.match(html, /aria-label="Edit resume line 3" aria-expanded="true"/);
  assert.match(html, /<label for="[^"]+">Change this line<\/label><input id="[^"]+"/);
  assert.match(html, /type="checkbox".*Apply across the resume/);
  assert.match(html, /type="submit" disabled="">Revise/);
});

test('every cover sentence has its own editor, checked claims and citation details', async () => {
  const { createElement } = await import('react');
  const { renderToStaticMarkup } = await import('react-dom/server');
  const { FeedbackContext, usePacketFeedback } = await import('../../app/review/line-editor');
  const { PacketSection } = await import('../../app/review/packet-sections');
  const { makePacket } = await import('../fixtures/workspace');
  const { packet, job, review } = makePacket('clear', 0);
  function Cover() {
    const controller = usePacketFeedback(packet, false);
    return createElement(FeedbackContext.Provider, { value: controller }, createElement(PacketSection, {
      section: 'cover_letter', packet, job, review, flagged: new Set<string>(),
    }));
  }
  const html = renderToStaticMarkup(createElement(Cover));
  for (const [i, sentence] of packet.cover_letter.sentences.entries()) {
    assert.ok(html.includes('aria-label="Edit cover sentence ' + (i + 1) + '"'));
    assert.ok(html.includes('Sentence ' + (i + 1) + ' · supported'));
    assert.ok(html.includes(sentence.claims[0].basis + ' · supported'));
  }
  assert.match(html, />Employer posting<\/a>/);
  assert.match(html, />Original resume<\/a>/);
});
