import type { Page } from '@playwright/test';
import { expectCleanLayout, expectStable } from './support/checks';
import { tabTo } from './support/keyboard';
import { PASSWORD, expect, loaded, test } from './support/test';
import { INCIDENTS, NEW_PASSWORD, button, fillPassword } from './support/views';

const DONE = 'Password changed. Your other sessions have ended.';

const signIn = async (page: Page, name: string, password: string): Promise<void> => {
  await page.getByLabel('Username').fill(name);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await button(page, 'Sign in').click();
};

test('a temporary password is replaced first, then the wanted page opens', async ({
  page,
  gate,
}) => {
  await page.goto(`/incidents/${INCIDENTS.resolved}`);
  await signIn(page, 'nia', PASSWORD);
  await expect(page).toHaveURL('/password');
  await expect(page).toHaveTitle('Choose your own password | Nightshift');
  await expect(page.getByRole('main')).toBeFocused();
  await expect(page.getByText('Your password is temporary.')).toBeVisible();

  // No Live page opens, by link or by address, and none of their data is asked for.
  await page.getByRole('link', { name: 'Nightshift' }).click();
  await expect(page).toHaveURL('/password');
  // Replay does not need it.
  await page.getByRole('link', { name: 'Replay', exact: true }).click();
  await expect(page).toHaveURL('/replays');
  await loaded(page);
  await page.getByRole('link', { name: 'Live', exact: true }).click();
  await expect(page).toHaveURL('/password');
  expect(gate.requests.filter((url) => /api\/v1\/(state|incidents|audit)/.test(url))).toEqual([]);

  await fillPassword(page, PASSWORD, NEW_PASSWORD);
  await expect(page).toHaveURL(`/incidents/${INCIDENTS.resolved}`);
  await expect(page.locator('.watch')).toBeVisible();
  await expect(page.locator('[aria-live="polite"]').last()).toContainText(DONE);

  // The new token works for the next change.
  await button(page, 'Sign out').click();
  await expect(page).toHaveURL('/sign-in');
  gate.expectFailure(/auth\/login$/, 401);
  await signIn(page, 'nia', PASSWORD);
  await expect(page.getByRole('alert')).toBeVisible();
  await signIn(page, 'nia', NEW_PASSWORD);
  await expect(page).toHaveURL('/');
});

test('a reload does not get around it, and signing out is possible', async ({ app, page }) => {
  await app.open('/', 'nia');
  await expect(page).toHaveURL('/password');
  await page.goto(`/incidents/${INCIDENTS.resolved}`);
  await expect(page).toHaveURL('/password');
  await button(page, 'Sign out').click();
  await expect(page).toHaveURL('/sign-in');
});

test('a password that becomes temporary meanwhile leads there and back', async ({
  app,
  page,
  mock,
  gate,
}) => {
  gate.expectFailure(/api\/v1/, 403);
  await app.open('/', 'operator');
  await mock.set({ state: 'temporary-password' });
  await button(page, 'Advance 1 minute').click();
  await expect(page).toHaveURL('/password');
  await expect(page.getByText('Your password is temporary.')).toBeVisible();
  await fillPassword(page, PASSWORD, NEW_PASSWORD);
  await expect(page).toHaveURL('/');
  await button(page, 'Advance 1 minute').click();
  await expect(page.getByText('It is 09:36 in the shop')).toBeVisible();
});

test('a wrong current password is said on its field', async ({ app, page, gate }) => {
  gate.expectFailure(/auth\/password$/, 422);
  await app.open('/password', 'viewer');
  await fillPassword(page, 'not-the-password', NEW_PASSWORD);
  const current = page.getByLabel('Current password', { exact: true });
  await expect(current).toBeFocused();
  await expect(current).toHaveAttribute('aria-invalid', 'true');
  await expect(current).toHaveAccessibleDescription('This is not your current password.');
});

test('says how long to wait after five attempts', async ({ app, page, gate }) => {
  gate.expectFailure(/auth\/password$/, 422);
  gate.expectFailure(/auth\/password$/, 429);
  await app.open('/password', 'viewer');
  for (let i = 0; i < 5; i++) {
    const answer = page.waitForResponse('**/auth/password');
    await fillPassword(page, `not-the-password-${i}`, NEW_PASSWORD);
    await answer;
    await expect(page.getByLabel('Current password', { exact: true })).toBeFocused();
  }
  await fillPassword(page, PASSWORD, NEW_PASSWORD);
  await expect(page.getByRole('alert')).toHaveText(
    'Too many attempts. Wait 5 minutes, then try again.',
  );
  await expect(page.getByRole('alert')).toBeFocused();
});

test('takes a pasted password', async ({ app, page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await app.open('/password', 'viewer');
  await page.evaluate((text) => navigator.clipboard.writeText(text), NEW_PASSWORD);
  for (const label of ['New password', 'New password again']) {
    await page.getByLabel(label, { exact: true }).focus();
    await page.keyboard.press('ControlOrMeta+V');
    await expect(page.getByLabel(label, { exact: true })).toHaveValue(NEW_PASSWORD);
  }
});

for (const width of [360, 768, 1280, 1920]) {
  test(`from the header by keyboard, and nothing moves, at ${width}px`, async ({ app, page }) => {
    await page.setViewportSize({ width, height: 800 });
    await app.open('/', 'approver');
    const { keyboard } = page;
    if (width < 768) {
      await tabTo(page, button(page, 'Menu'));
      await keyboard.press('Enter');
    }
    const signOut = await button(page, 'Sign out').boundingBox();
    expect(signOut?.height, 'its words stay on one line').toBeLessThan(50);
    await tabTo(page, page.getByRole('link', { name: 'Change password' }));
    await keyboard.press('Enter');
    await expect(page).toHaveURL('/password');
    await expect(page.getByRole('main')).toBeFocused();

    await tabTo(page, page.getByLabel('Current password', { exact: true }));
    await keyboard.type(PASSWORD);
    await tabTo(page, page.getByLabel('New password', { exact: true }));
    await keyboard.type(NEW_PASSWORD);
    await tabTo(page, button(page, 'Show new password'));
    await keyboard.press('Space');
    await expect(page.getByLabel('New password', { exact: true })).toHaveAttribute('type', 'text');
    await tabTo(page, page.getByLabel('New password again', { exact: true }));
    await keyboard.type(NEW_PASSWORD);
    const form = page.locator('form');
    const before = await form.boundingBox();
    await keyboard.press('Enter');
    await expect(form.getByText(DONE)).toBeVisible();
    expect(await form.boundingBox()).toEqual(before);
    await expect(page.locator('[aria-live="polite"]').last()).toContainText(DONE);
    await expect(page.getByLabel('New password', { exact: true })).toHaveValue('');
    await expectStable(page, 'password');
    await expectCleanLayout(page, 'password');
  });
}
