import { defineConfig } from '@playwright/test';
import base from './playwright.config';

/** `npm run screenshots`: every view and state at every width in both themes, into web/screenshots. */
export default defineConfig({
  ...base,
  projects: [{ name: 'screenshots', testMatch: 'screenshots.spec.ts' }],
});
