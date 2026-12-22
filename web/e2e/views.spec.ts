import { expectAccessible, expectCleanLayout, expectStable, settled } from './support/checks';
import { test } from './support/test';
import { VIEWS } from './support/views';

const WIDTHS = [
  { width: 360, height: 740 },
  { width: 768, height: 1024 },
  { width: 1280, height: 800 },
  { width: 1920, height: 1080 },
];

for (const view of VIEWS) {
  test.describe(view.name, () => {
    for (const viewport of WIDTHS) {
      test(`${view.name} at ${viewport.width}`, async ({ app, page }) => {
        await page.setViewportSize(viewport);
        // A settling entry is half transparent for a moment, which is no contrast failure.
        await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
        await view.open(app);
        await expectStable(page, view.name);
        for (const colorScheme of ['dark', 'light'] as const) {
          await page.emulateMedia({ reducedMotion: 'reduce', colorScheme });
          await settled(page);
          const where = `${view.name}, ${viewport.width}px, ${colorScheme}`;
          await expectCleanLayout(page, where);
          if (viewport.width === 360 || viewport.width === 1280) {
            await expectAccessible(page, where);
          }
        }
      });
    }
  });
}
