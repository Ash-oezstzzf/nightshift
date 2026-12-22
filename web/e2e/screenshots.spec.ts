import { settled } from './support/checks';
import { test } from './support/test';
import { VIEWS } from './support/views';

const WIDTHS = [360, 768, 1280, 1920];

/** Not a test of anything: writes screenshots/<view>-<width>-<theme>.png for the review by eye. */
for (const view of VIEWS) {
  for (const width of WIDTHS) {
    test(`${view.name} at ${width}`, async ({ app, page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 740 : 900 });
      await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
      await view.open(app);
      for (const [colorScheme, theme] of [
        ['dark', 'night'],
        ['light', 'dawn'],
      ] as const) {
        await page.emulateMedia({ reducedMotion: 'reduce', colorScheme });
        await settled(page);
        await page.screenshot({
          path: `screenshots/${view.name}-${width}-${theme}.png`,
          fullPage: true,
        });
      }
    });
  }
}
