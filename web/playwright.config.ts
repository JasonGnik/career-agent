import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  workers: process.env.CI ? 2 : undefined,
  forbidOnly: !!process.env.CI,
  use: {
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    timezoneId: 'America/Chicago',
    locale: 'en-US',
    serviceWorkers: 'block',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'functional', testMatch: /e2e\/.*\.spec\.ts/ },
    { name: 'screenshots', testMatch: 'screens.spec.ts' },
  ],
  webServer: {
    command: `next ${process.env.CI ? 'start' : 'dev'} --hostname 127.0.0.1 --port ${process.env.CAREER_WEB_PORT || '0'}`,
    // Let the OS allocate the port. Playwright passes the captured address to its baseURL fixture.
    wait: { stdout: new RegExp('Local:\\s+(?<PLAYWRIGHT_TEST_BASE_URL>http://127\\.0\\.0\\.1:\\d+)\\s') },
    env: { NEXT_TELEMETRY_DISABLED: '1' },
    timeout: 90_000,
  },
});
