import { expect, test } from '@playwright/test';
import { cpSync, existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { HtmlValidate } from 'html-validate';

test('build and check the static download site', async ({ page }, testInfo) => {
  const output = testInfo.outputPath('site');
  cpSync('../site', output, { recursive: true });
  const validator = new HtmlValidate({ extends: ['html-validate:recommended'] });
  const pages = new Map([
    ['/', 'index.html'],
    ['/privacy', 'privacy/index.html'],
    ['/terms', 'terms/index.html'],
    ['/404.html', '404.html'],
  ]);
  const origin = 'https://career-agent.test';
  const unexpected: string[] = [];
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    const path = pages.get(url.pathname) ?? url.pathname;
    if (url.origin === origin && existsSync(join(output, path))) {
      await route.fulfill({ path: join(output, path) });
      return;
    }
    unexpected.push(url.href);
    await route.abort();
  });

  const release = 'https://github.com/JasonGnik/career-agent/releases/latest/download/';
  const downloads = [release + 'Career-Agent-mac-arm64.dmg', release + 'Career-Agent-win-x64.exe'];
  const links = new Set([
    ...pages.keys(), ...downloads, 'mailto:kingjay2002@gmail.com',
    'https://developers.google.com/workspace/gmail/api/auth/scopes',
    'https://developers.google.com/terms/api-services-user-data-policy',
    'https://myaccount.google.com/connections',
  ]);
  for (const [path, file] of pages) {
    const report = await validator.validateString(readFileSync(join(output, file), 'utf8'));
    expect(report.results).toEqual([]);
    await page.goto(origin + path);
    await page.evaluate(() => document.fonts.ready);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    const hrefs = await page.locator('a').evaluateAll(nodes => nodes.map(a => a.getAttribute('href')));
    for (const href of hrefs) expect(links).toContain(href);
    expect(hrefs).toEqual(expect.arrayContaining(['/', '/privacy', '/terms']));
    if (path === '/') {
      await expect(page.locator(`a[href="${downloads[0]}"]`)).toContainText('Apple silicon');
      await expect(page.locator(`a[href="${downloads[1]}"]`)).toContainText('x64');
    }
  }
  expect(unexpected).toEqual([]);
});
