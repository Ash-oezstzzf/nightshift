import type { Page } from '@playwright/test';
import type { RealServer } from './support/real-server.mjs';
import { expect, loaded, test as base } from './support/test';
import { button, fillPassword } from './support/views';

/** The real server and its throwaway users. Everything else in these tests is what a person does. */
const test = base.extend<object, { real: RealServer }>({
  real: [
    // eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from the pattern
    async ({}, use) => {
      const { startReal } = await import('./support/real-server.mjs');
      const server = await startReal();
      await use(server);
      await server.stop();
    },
    { scope: 'worker' },
  ],
  baseURL: async ({ real }, use) => use(real.url),
});

/** Made up for each run. The words keep it clear of the server's rules. */
const newPassword = (): string => `lantern-harbour-${crypto.randomUUID()}`;

async function signIn(page: Page, name: string, password: string): Promise<void> {
  await page.getByLabel('Username').fill(name);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await button(page, 'Sign in').click();
}

const shop = (page: Page) => page.getByRole('heading', { name: 'The shop', exact: true });

test('from a temporary password to the audit log', async ({ page, real, gate }) => {
  const temporary = newPassword();
  const own = newPassword();
  real.addUser('riley', 'approver', temporary);

  await page.goto('/');
  await expect(page).toHaveURL('/sign-in');
  await signIn(page, 'riley', temporary);
  await expect(page).toHaveURL('/password');
  await expect(page.getByText('Your password is temporary.')).toBeVisible();

  gate.expectFailure(/auth\/password$/, 422);
  await fillPassword(page, 'not-the-password', own);
  await expect(page.getByLabel('Current password', { exact: true })).toHaveAccessibleDescription(
    'This is not your current password.',
  );
  await fillPassword(page, temporary, 'password-1234567');
  await expect(page.getByLabel('New password', { exact: true })).toHaveAccessibleDescription(
    /too easy to guess\. Use 12 to 128 characters/,
  );
  await fillPassword(page, temporary, own);
  await expect(shop(page)).toBeVisible();
  await expect(page).toHaveURL('/');
  await loaded(page);
  await expect(page.getByRole('banner')).toContainText('riley (approver)');

  // Break the shop.
  await expect(page.getByText('All quiet. No alerts are firing.')).toBeVisible();
  await page.getByLabel('Scenario', { exact: true }).selectOption({ index: 1 });
  await button(page, 'Load scenario').click();
  const investigate = button(page, /^Investigate/).first();
  await expect(investigate).toBeVisible();
  const clock = page.getByText(/^It is \d\d:\d\d in the shop/);
  const before = await clock.textContent();
  await button(page, 'Advance 5 minutes').click();
  await expect(clock).not.toHaveText(before ?? '');
  await expect(investigate).toBeVisible();

  // There is no model.
  await expect(page.getByText("The model isn't available. Start Ollama")).toBeVisible();
  await expect(investigate).toBeDisabled();
  await expect(investigate).toHaveAccessibleDescription(
    "Investigations need the model, and it isn't available.",
  );

  const audit = page.getByRole('region', { name: 'Audit log entries, newest first' });
  for (const action of [
    'auth.login',
    'user.password_change_refused',
    'user.password_changed',
    'sim.reset',
    'sim.advanced',
  ]) {
    await expect(audit.getByRole('cell', { name: action, exact: true }).first()).toBeVisible();
  }

  await button(page, 'Sign out').click();
  await expect(page).toHaveURL('/sign-in');
  await page.goto('/');
  await expect(page).toHaveURL('/sign-in');

  gate.expectFailure(/auth\/login$/, 401);
  await signIn(page, 'riley', temporary);
  await expect(page.getByRole('alert')).toHaveText(
    'Sign-in failed. Check your username and password.',
  );
  await signIn(page, 'riley', own);
  await expect(shop(page)).toBeVisible();
});

test('a start that the server refuses for want of a model is explained', async ({
  page,
  real,
  gate,
}) => {
  const temporary = newPassword();
  real.addUser('sam', 'operator', temporary);
  gate.expectFailure(/api\/v1\/incidents$/, 503);
  // As if the model had gone since the last look.
  await page.route('**/api/v1/ready', (route) =>
    route.fulfill({
      json: {
        status: 'ready',
        checks: { simulator: 'ok', runbooks: 'ok', audit_log: 'ok', model: 'ok' },
      },
    }),
  );
  await page.goto('/sign-in');
  await signIn(page, 'sam', temporary);
  await fillPassword(page, temporary, newPassword());
  await expect(shop(page)).toBeVisible();
  await expect(page.getByText('Only approvers can read the audit log.')).toBeVisible();

  // Checked by the browser, then by the server.
  await page.getByLabel('What looks wrong?').fill('Checkout looks slow.');
  await button(page, 'Start investigation').click();
  await expect(page.getByRole('alert')).toContainText("The model isn't available.");
});

test('Replay plays without an account', async ({ page }) => {
  await page.goto('/replays');
  await loaded(page);
  await page.locator('.run__link').first().click();
  await page.getByRole('radio', { name: '4x' }).check({ force: true });
  await expect(page.getByText('Playing.')).toBeVisible();
  await expect(page.locator('.entry__marker--step').nth(1)).toBeVisible({ timeout: 60_000 });
});
