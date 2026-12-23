import type { Page } from '@playwright/test';
import { SAMPLE_REPLAYS } from '../src/testing/fixtures';
import { expectAccessible, expectCleanLayout } from './support/checks';
import { expect, loaded, test as base } from './support/test';
import { button } from './support/views';

/** The static, Replay-only build under its base path. It must never look for a server. */
const test = base.extend({
  baseURL: async ({ pagesServer }, use) => use(pagesServer.url),
  gate: async ({ gate }, use) => {
    await use(gate);
    expect(
      gate.requests.filter((url) => url.includes('/api/')),
      'no request to an API',
    ).toEqual([]);
  },
});

/** Lets recorded time pass until `done` shows. */
async function playUntil(page: Page, done: ReturnType<Page['locator']>): Promise<void> {
  for (let i = 0; i < 120 && !(await done.isVisible()); i++) await page.clock.runFor(2_000);
  await expect(done).toBeVisible();
}

test('plays a run from the list to its end, and waits for the person', async ({ page }) => {
  await page.clock.install();
  await page.goto('./');
  await expect(page).toHaveURL(/\/nightshift\/replays$/);
  await loaded(page);
  await expect(page.locator('meta[http-equiv="Content-Security-Policy"]')).toHaveCount(1);
  await expect(page.getByRole('link', { name: 'Live' })).toHaveCount(0);
  await page.getByRole('link', { name: 'Checkout is failing orders' }).click();
  await expect(page.getByText('Recorded run: qwen3:4b')).toBeVisible();
  await expect(page.getByText('Playing.')).toBeVisible();

  await button(page, 'Pause').click();
  await page.clock.runFor(1_000);
  const steps = await page.locator('.entry').count();
  await page.clock.runFor(60_000);
  await expect(page.locator('.entry')).toHaveCount(steps);
  await button(page, 'Play').click();
  await page.getByRole('radio', { name: '4x' }).check({ force: true });

  const approve = button(page, 'Approve rollback');
  await playUntil(page, approve);
  const waiting = page.getByText('Waiting for you: approve or reject the fix.');
  await expect(waiting).toBeVisible();
  await page.clock.runFor(120_000);
  await expect(waiting).toBeVisible();

  await approve.click();
  await page.getByRole('dialog').getByRole('button', { name: 'Approve rollback' }).click();
  await playUntil(page, page.getByText('The run ended.'));
  await expect(page.locator('.incident-head app-status-pill')).toHaveText('Resolved');
  await expect(page.getByRole('heading', { name: 'Postmortem', exact: true })).toBeVisible();

  await button(page, 'Restart').click();
  await playUntil(page, approve);
  await button(page, 'Reject fix').click();
  await page.getByRole('dialog').getByRole('button', { name: 'Reject fix' }).click();
  await expect(page.getByText('Ended with your rejection.')).toBeVisible();
});

test('an address deep in the app opens directly', async ({ page, gate }) => {
  // Static hosting answers with 404.html and that status; the app then shows the page.
  gate.expectFailure(/replays\/sample-no-incident$/, 404);
  await page.goto('replays/sample-no-incident');
  await expect(page.getByText('Playing.')).toBeVisible();
});

test('hostile text in a recording stays text', async ({ page, gate }) => {
  gate.expectFailure(/replays\/sample-checkout-deploy$/, 404);
  const hostile = '<img src="x" onerror="window.ran = true"><script>window.ran = true</script>';
  const texts = ['title', 'summary', 'reason', 'message', 'impact', 'root_cause', 'fix', 'event'];
  await page.route('**/replays/sample-checkout-deploy.json', async (route) => {
    const file: unknown = SAMPLE_REPLAYS.find((r) => r.id === 'sample-checkout-deploy');
    const poison = (value: unknown, key = ''): unknown => {
      if (typeof value === 'string') return texts.includes(key) ? `${hostile} ${value}` : value;
      if (Array.isArray(value)) return value.map((item) => poison(item, key));
      if (typeof value !== 'object' || value === null) return value;
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, poison(v, k)]));
    };
    await route.fulfill({ json: poison(file) });
  });
  await page.clock.install();
  await page.goto('replays/sample-checkout-deploy');
  await playUntil(page, button(page, 'Approve rollback'));
  await button(page, 'Approve rollback').click();
  await page.getByRole('dialog').getByRole('button', { name: 'Approve rollback' }).click();
  await playUntil(page, page.getByText('The run ended.'));
  await expect(page.getByRole('heading', { level: 1 })).toContainText('<img src="x"');
  await expect(page.locator('main img, main script')).toHaveCount(0);
  expect(await page.evaluate(() => 'ran' in window)).toBe(false);
});

for (const width of [360, 1280]) {
  test(`the list and a run have no accessibility or layout problem at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('./');
    await loaded(page);
    for (const where of ['list', 'run']) {
      if (where === 'run') {
        await page.locator('.run__link').first().click();
        await expect(page.locator('.entry').first()).toBeVisible();
        await button(page, 'Pause').click();
      }
      for (const colorScheme of ['dark', 'light'] as const) {
        await page.emulateMedia({ reducedMotion: 'reduce', colorScheme });
        await expectCleanLayout(page, `${where} ${colorScheme}`);
        await expectAccessible(page, `${where} ${colorScheme}`);
      }
    }
  });
}
