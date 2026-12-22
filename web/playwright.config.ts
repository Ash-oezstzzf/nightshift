import { defineConfig } from '@playwright/test';
import { env } from './e2e/support/env';

/**
 * End-to-end tests against the production build. Every worker starts a mock API of its own on a free port,
 * so the tests change its state freely and still run side by side.
 *
 *   PW_CHANNEL   an installed browser, such as msedge; without it the Chromium that Playwright installs
 *   PW_WORKERS   how many run at once
 */
export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  globalSetup: './e2e/support/build-pages.mjs',
  fullyParallel: true,
  forbidOnly: !!env['CI'],
  retries: 0,
  workers: env['PW_WORKERS'] ? Number(env['PW_WORKERS']) : env['CI'] ? '100%' : 7,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: env['CI'] ? [['github'], ['list']] : [['line']],
  use: {
    channel: env['PW_CHANNEL'],
    viewport: { width: 1280, height: 800 },
    locale: 'en-GB',
    timezoneId: 'Europe/London',
    colorScheme: 'dark',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'app', testIgnore: ['pages.spec.ts', 'real.spec.ts', 'screenshots.spec.ts'] },
    { name: 'pages', testMatch: 'pages.spec.ts' },
  ],
});
