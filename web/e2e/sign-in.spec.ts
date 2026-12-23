import { PASSWORD, expect, loaded, test } from './support/test';
import { INCIDENTS, button } from './support/views';

const fill = async (page: import('@playwright/test').Page, name: string, password: string) => {
  await page.getByLabel('Username').fill(name);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await button(page, 'Sign in').click();
};

test('signs in and out', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveURL('/sign-in');
  await expect(page).toHaveTitle('Sign in | Nightshift');
  await fill(page, 'ash', PASSWORD);
  await expect(page.getByRole('heading', { name: 'The shop', exact: true })).toBeVisible();
  await expect(page).toHaveURL('/');
  await expect(page.getByRole('banner')).toContainText('ash (approver)');

  await button(page, 'Sign out').click();
  await expect(page).toHaveURL('/sign-in');
  await page.goto('/');
  await expect(page).toHaveURL('/sign-in');
});

test('says that a wrong password is wrong, without saying which part', async ({ page, gate }) => {
  gate.expectFailure(/auth\/login$/, 401);
  await page.goto('/sign-in');
  await fill(page, 'ash', 'not-the-password');
  await expect(page.getByRole('alert')).toHaveText(
    'Sign-in failed. Check your username and password.',
  );
  const password = page.getByLabel('Password', { exact: true });
  await expect(password).toBeFocused();
  await expect(password).toHaveAttribute('aria-invalid', 'true');
  await password.fill(PASSWORD);
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'The shop', exact: true })).toBeVisible();
});

test('focuses the first field that is missing', async ({ page }) => {
  await page.goto('/sign-in');
  await button(page, 'Sign in').click();
  await expect(page.getByLabel('Username')).toBeFocused();
  await expect(page.getByLabel('Username')).toHaveAccessibleDescription('Enter your username.');
});

test('says how long to wait after too many attempts', async ({ page, mock, gate }) => {
  gate.expectFailure(/auth\/login$/, 429);
  await page.goto('/sign-in');
  await mock.set({ state: 'rate-limited' });
  await fill(page, 'ash', PASSWORD);
  await expect(page.getByRole('alert')).toHaveText(
    'Too many attempts. Wait 30 seconds, then try again.',
  );
});

test('comes back to the page a person wanted', async ({ page }) => {
  await page.goto(`/incidents/${INCIDENTS.resolved}`);
  await expect(page).toHaveURL('/sign-in');
  await fill(page, 'vera', PASSWORD);
  await expect(page).toHaveURL(`/incidents/${INCIDENTS.resolved}`);
  await expect(page.locator('.watch')).toBeVisible();
});

test('says that the session ended and returns after signing in', async ({
  app,
  page,
  mock,
  gate,
}) => {
  gate.expectFailure(/api\/v1/, 401);
  await app.open('/', 'operator');
  await mock.set({ state: 'session-expired' });
  await button(page, 'Advance 1 minute').click();
  await expect(page).toHaveURL('/sign-in');
  await expect(page.getByText('Your session ended. Sign in again.')).toBeVisible();
  await fill(page, 'omar', PASSWORD);
  await expect(page.getByRole('heading', { name: 'The shop', exact: true })).toBeVisible();
});

test('leads to the recorded runs without an account', async ({ page }) => {
  await page.goto('/sign-in');
  await page.getByRole('link', { name: 'Watch a recorded run' }).click();
  await expect(page).toHaveURL('/replays');
  await loaded(page);
  await expect(page.locator('.run').first()).toBeVisible();
});
