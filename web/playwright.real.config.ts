import { defineConfig } from '@playwright/test';
import base from './playwright.config';

/** `npm run e2e:real`: a short run against the real server without a model, not the mock API. */
export default defineConfig({
  ...base,
  workers: 1,
  timeout: 120_000,
  projects: [{ name: 'real', testMatch: 'real.spec.ts' }],
});
