import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { ProviderForm, type Settings } from '../../app/settings/provider';

const settings: Settings = {
  openai_model: "gpt-4.1-mini", openai_key_set: false,
  gemini_model: "gemini-3.1-flash-lite", gemini_key_set: false,
  model_provider: 'anthropic', model: 'sample-model', codex_available: false, codex_model: 'gpt-6-luna',
  anthropic_console_available: false, anthropic_console_connected: false,
  anthropic_key_set: true, live_enabled: true, submit_enabled: false,
  run_cap_usd: 1, total_cap_usd: 10, input_rate: 0.1, output_rate: 0.5,
  locked: [], read_only: false, gmail_connected: false, gmail_configured: false,
  gmail_provider: 'direct', composio_configured: false,
};

function render(changes: Partial<Settings>) {
  return renderToStaticMarkup(createElement(ProviderForm, { settings: { ...settings, ...changes }, onSettings() {} }));
}

test('Anthropic shows the configured model and rates without exposing stored keys', () => {
  const html = render({ locked: ['anthropic_api_key'] });
  assert.match(html, /sample-model/);
  assert.match(html, /name="input_rate" value="0.1"/);
  assert.match(html, /name="output_rate" value="0.5"/);
  assert.match(html, /Key set/);
  assert.match(html, /Managed/);
  assert.doesNotMatch(html, /Replace Anthropic key|type="password"/);
  assert.match(html, /interview answers to prepare your profile/);
});

test('Codex offers installation help only when missing and needs no Anthropic inputs', () => {
  const html = render({ model_provider: 'codex' });
  assert.match(html, /Codex CLI not found/);
  assert.match(html, /name="codex_model" value="gpt-6-luna"/);
  assert.match(html, /Codex uses medium reasoning effort/);
  assert.match(html, /Install Codex<\/a>/);
  assert.doesNotMatch(html, /npm install/);
  assert.doesNotMatch(html, /anthropic_api_key|input_rate|output_rate/);
  const detected = render({ model_provider: 'codex', codex_available: true });
  assert.match(detected, /Codex CLI detected/);
  assert.doesNotMatch(detected, /Install Codex|npm install/);
});
