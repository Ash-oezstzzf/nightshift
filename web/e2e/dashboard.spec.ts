import { tabTo } from './support/keyboard';
import { expect, test } from './support/test';
import { button, startRun } from './support/views';

test('a viewer sees the shop and why nothing can be started', async ({ app, page, gate }) => {
  await app.open('/', 'viewer');
  const investigate = button(page, /^Investigate/).first();
  await expect(investigate).toBeDisabled();
  await expect(investigate).toHaveAccessibleDescription(
    "Your role (viewer) can't start investigations. Ask someone with the operator role.",
  );
  await expect(
    page.getByText("Your role (viewer) can't change the shop. Ask someone with the operator role."),
  ).toBeVisible();
  await expect(button(page, 'Inject fault')).toHaveCount(0);
  const report = page.getByRole('region', { name: 'Report a problem' });
  const reason =
    "Your role (viewer) can't start investigations. Ask someone with the operator role.";
  await expect(report.getByLabel('What looks wrong?')).toBeDisabled();
  await expect(button(page, 'Start investigation')).toBeDisabled();
  await expect(button(page, 'Start investigation')).toHaveAccessibleDescription(reason);
  await expect(page.getByText('Only approvers can read the audit log.')).toBeVisible();
  expect(gate.requests.filter((url) => url.includes('/audit'))).toEqual([]);
});

test('an operator can investigate and change the shop, but not read the audit log', async ({
  app,
  page,
  gate,
}) => {
  await app.open('/', 'operator');
  await expect(button(page, /^Investigate/).first()).toBeEnabled();
  await expect(button(page, 'Inject fault')).toBeEnabled();
  await expect(page.getByLabel('What looks wrong?')).toBeEnabled();
  await expect(page.getByText('Only approvers can read the audit log.')).toBeVisible();
  expect(gate.requests.filter((url) => url.includes('/audit'))).toEqual([]);
});

test('an approver also reads the audit log', async ({ app, page }) => {
  await app.open('/', 'approver');
  await expect(page.getByRole('region', { name: 'Audit log' }).getByRole('table')).toBeVisible();
});

test('lists that scroll show that there is more, and the keyboard scrolls them', async ({
  app,
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await app.open('/', 'approver');
  const box = (name: string) => page.getByRole('region', { name, exact: true });
  for (const [name, more, key] of [
    ['Incidents, newest first', /scroll-region--more-below/, 'End'],
    ['Audit log entries, newest first', /scroll-region--more-aside/, 'ArrowRight'],
  ] as const) {
    const region = page.locator('app-scroll-region').filter({ has: box(name) });
    await expect(region).toHaveClass(more);
    await tabTo(page, box(name));
    await page.keyboard.press(key);
    for (let i = 0; i < 20 && key === 'ArrowRight'; i++) await page.keyboard.press(key);
    await expect(region).not.toHaveClass(more);
  }
  // With room for every column nothing is marked.
  await page.setViewportSize({ width: 1920, height: 1080 });
  await expect(page.locator('.scroll-region--more-aside')).toHaveCount(0);
});

test('service details open from the tile and give focus back', async ({ app, page }) => {
  await app.open('/', 'viewer');
  const tile = button(page, 'checkout');
  await tile.click();
  const dialog = page.getByRole('dialog', { name: 'checkout' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('heading', { name: 'checkout', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(tile).toBeFocused();
});

test('resetting asks first, and cancelling changes nothing', async ({ app, page }) => {
  await app.open('/', 'operator');
  const reset = button(page, 'Reset shop');
  await reset.click();
  const dialog = page.getByRole('dialog', { name: 'Reset the shop?' });
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(dialog).toBeHidden();
  await expect(reset).toBeFocused();
  await expect(button(page, /^Investigate/)).toHaveCount(1);

  await reset.click();
  await dialog.getByRole('button', { name: 'Reset shop' }).click();
  await expect(page.getByText('All quiet. No alerts are firing.')).toBeVisible();
  await expect(reset).toBeFocused();
});

test('keeps a refused fault in the form and says what is wrong', async ({ app, page, mock }) => {
  await mock.set({ state: 'healthy' });
  await app.open('/', 'operator');
  await page.getByLabel('Fault', { exact: true }).selectOption({ label: 'Bad deploy' });
  await page.getByLabel('Target').selectOption('checkout');
  await page.getByLabel('Error rate', { exact: true }).fill('4');
  await button(page, 'Inject fault').click();
  const rate = page.getByLabel('Error rate', { exact: true });
  await expect(rate).toBeFocused();
  await expect(rate).toHaveAccessibleDescription('Enter a number from 0.05 to 0.9.');
});

test('without the model, Investigate says why, until the model is back', async ({
  app,
  page,
  mock,
}) => {
  await mock.set({ state: 'offline-model' });
  await app.open('/', 'operator');
  await expect(page.getByText('ollama pull qwen3:4b')).toBeVisible();
  const investigate = button(page, /^Investigate/).first();
  await expect(investigate).toBeDisabled();
  await expect(investigate).toHaveAccessibleDescription(
    "Investigations need the model, and it isn't available.",
  );
  await mock.set({ state: 'alerting' });
  await button(page, 'Try again').click();
  await expect(investigate).toBeEnabled();
  await expect(page.getByText('ollama pull qwen3:4b')).toBeHidden();
});

test('offline and back', async ({ app, page, mock, gate }) => {
  gate.expectFailure(/api\/v1/, 'failed');
  await app.open('/', 'operator');
  await mock.set({ state: 'offline' });
  await button(page, 'Advance 1 minute').click();
  const banner = page
    .getByRole('alert')
    .filter({ hasText: "Can't reach the Nightshift server at" });
  await expect(banner).toBeVisible();
  await expect(banner.getByRole('link', { name: 'Watch a recorded run' })).toBeVisible();
  await expect(button(page, /^Investigate/).first()).toBeDisabled();
  await mock.set({ state: 'healthy' });
  await banner.getByRole('button', { name: 'Try again' }).click();
  await expect(banner).toBeHidden();
  await expect(page.getByText('All quiet. No alerts are firing.')).toBeVisible();
});

test('one investigation at a time, with a way to the running one', async ({ app, page }) => {
  const id = await startRun(app, 'operator', { hold: 'step.finished#2' });
  await app.open('/');
  await expect(button(page, /^Investigate/).first()).toBeDisabled();
  await expect(
    page.getByText('An investigation is already running. Wait for it to finish.').first(),
  ).toBeVisible();
  await page.getByRole('link', { name: 'Open the running investigation' }).first().click();
  await expect(page).toHaveURL(`/incidents/${id}`);
});

test('a start the server refuses as busy is explained', async ({ app, page, mock, gate }) => {
  gate.expectFailure(/api\/v1\/incidents$/, 409);
  await app.open('/', 'operator');
  await mock.set({ state: 'busy' });
  await button(page, /^Investigate/)
    .first()
    .click();
  await expect(page.getByRole('alert')).toContainText('An investigation is already running.');
});

test('theme and mode survive a reload', async ({ app, page }) => {
  await app.open('/', 'viewer');
  const theme = page.locator('html');
  await button(page, 'Use the light theme').click();
  await expect(theme).toHaveAttribute('data-theme', 'light');
  await page.reload();
  await expect(theme).toHaveAttribute('data-theme', 'light');
  await expect(button(page, 'Use the dark theme')).toBeVisible();

  await page
    .getByRole('navigation', { name: 'Mode' })
    .getByRole('link', { name: 'Replay' })
    .click();
  await expect(page).toHaveURL('/replays');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Recorded runs' })).toBeVisible();
  await expect(
    page.getByRole('navigation', { name: 'Mode' }).getByRole('link', { name: 'Replay' }),
  ).toHaveAttribute('aria-current', 'true');
});

test('?mode=replay opens the recorded runs', async ({ page }) => {
  await page.goto('/?mode=replay');
  await expect(page.getByRole('heading', { name: 'Recorded runs' })).toBeVisible();
});
