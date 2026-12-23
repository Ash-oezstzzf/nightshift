import type { Page } from '@playwright/test';
import { expectStable } from './support/checks';
import { expect, test } from './support/test';
import { INCIDENTS, button, startRun } from './support/views';

const status = (page: Page) => page.locator('.incident-head app-status-pill');
const inDialog = (page: Page, name: string) =>
  page.getByRole('dialog').getByRole('button', { name });

/** Everything the polite live region says from now on. */
async function listen(page: Page): Promise<() => Promise<string>> {
  await page.evaluate(() => {
    const heard: string[] = [];
    (window as unknown as { __heard: string[] }).__heard = heard;
    const region = document.querySelector('app-root > [aria-live="polite"]');
    if (!region) throw new Error('no live region');
    new MutationObserver(() => {
      if (region.textContent) heard.push(region.textContent);
    }).observe(region, { childList: true, characterData: true, subtree: true });
  });
  return () => page.evaluate(() => (window as unknown as { __heard: string[] }).__heard.join('\n'));
}

test('from a fault to the postmortem', async ({ app, page, mock }) => {
  await mock.set({ state: 'healthy', speed: 6 });
  await app.open('/', 'approver');
  await page.getByLabel('Fault', { exact: true }).selectOption({ label: 'Bad deploy' });
  await page.getByLabel('Target').selectOption('checkout');
  await button(page, 'Inject fault').click();
  await expect(
    page.getByRole('main').getByText('Bad deploy on checkout starts at 09:01.'),
  ).toBeVisible();
  await button(page, 'Advance 5 minutes').click();
  const heard = await listen(page);
  await button(page, /^Investigate/).click();
  await expect(page).toHaveURL(/\/incidents\/inc-[0-9a-f]{12}$/);
  await expect(status(page)).toHaveText('Investigating');
  await expect(page.locator('.entry__marker--step')).toHaveCount(6);
  await expect(status(page)).toHaveText('Waiting for approval');
  // News is gathered for a moment. Approving sooner would replace this message before it is read out.
  await expect.poll(heard).toContain('Waiting for approval.');

  // One decision, with everything it needs beside it.
  await button(page, 'Approve rollback').click();
  const question = page.getByRole('dialog', { name: 'Run rollback_deploy on checkout to v2.3.0?' });
  await expect(question).toContainText('to_version');
  await question.getByLabel('Note (optional)').fill('Same as last week.');
  await inDialog(page, 'Approve rollback').click();
  await expect(page.locator('#fix-title')).toBeFocused();
  await expect(page.locator('app-decision-panel')).toContainText('Rollback approved by ash');
  await expect(page.locator('app-decision-panel')).toContainText('Same as last week.');
  await expect(status(page)).toHaveText('Resolved');
  await expect(page.getByRole('table')).toContainText('Error rate');
  await expect(page.getByText('The shop recovered. Checked at 09:45.')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Postmortem', exact: true })).toBeVisible();

  // News is gathered for a moment before it is read out, so the last piece comes after the page.
  await expect.poll(heard).toContain('The postmortem is ready.');
  const said = await heard();
  // Which steps are read one by one depends on how many arrive together.
  expect(said).toMatch(/Step \d: /);
  expect(said).toContain('Diagnosis: checkout, Bad deploy.');
  expect(said).toContain('Resolved.');

  await page.getByRole('link', { name: 'Shop' }).click();
  await expect(page.getByText('All quiet. No alerts are firing.')).toBeVisible();
});

test('a rejected fix changes nothing', async ({ app, page }) => {
  const id = await startRun(app, 'approver', {});
  await app.open(`/incidents/${id}`);
  await button(page, 'Reject fix').click();
  await page.getByLabel('Note (optional)').fill('Not during the sale.');
  await inDialog(page, 'Reject fix').click();
  await expect(status(page)).toHaveText('Rejected');
  await expect(page.locator('app-decision-panel')).toContainText('The shop was not changed.');
  await expect(page.locator('app-decision-panel')).toContainText('Not during the sale.');
  await expect(button(page, 'Approve rollback')).toHaveCount(0);
});

test('a proposal that changed is not approved', async ({ app, page, mock, gate }) => {
  gate.expectFailure(/approve$/, 409);
  const id = await startRun(app, 'approver', {});
  await app.open(`/incidents/${id}`);
  await mock.set({ state: 'stale-proposal' });
  await button(page, 'Approve rollback').click();
  await inDialog(page, 'Approve rollback').click();
  const alert = page.locator('app-decision-panel').getByRole('alert');
  await expect(alert).toContainText('Your decision was not recorded.');
  await expect(button(page, 'Approve rollback')).toBeDisabled();
  await expect(button(page, 'Reject fix')).toBeDisabled();
  await mock.set({ state: 'alerting' });
  await button(page, 'Reload the incident').click();
  await expect(button(page, 'Approve rollback')).toBeEnabled();
});

test('only an approver can decide', async ({ app, page }) => {
  await app.open(`/incidents/${INCIDENTS.injection}`, 'operator');
  const approve = button(page, 'Approve flag change');
  await expect(approve).toBeDisabled();
  await expect(approve).toHaveAccessibleDescription(
    "Your role (operator) can't approve fixes. Ask someone with the approver role.",
  );
  await expect(button(page, 'Reject fix')).toBeDisabled();
});

test('cancelling a decision gives focus back', async ({ app, page }) => {
  await app.open(`/incidents/${INCIDENTS.injection}`, 'approver');
  for (const name of ['Approve flag change', 'Reject fix']) {
    await button(page, name).click();
    await expect(inDialog(page, 'Cancel')).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
    await expect(button(page, name)).toBeFocused();
  }
});

test('a dropped stream resumes where it stopped', async ({ app, page, mock, gate }) => {
  gate.expectFailure(/\/events$/, 'failed');
  const id = await startRun(app, 'approver', { hold: 'step.finished#2' });
  await app.open(`/incidents/${id}`);
  await expect(page.locator('.entry__marker--step')).toHaveCount(2);
  await mock.set({ drop: true });
  await expect(page.locator('.entry--now')).toContainText('Connection lost. Reconnecting.');
  await expect(page.locator('.entry--now')).toContainText('Choosing the next step...');
  await mock.set({ resume: true });
  await expect(button(page, 'Approve rollback')).toBeVisible();
  // Every step once, in order.
  await expect(page.locator('.entry__marker--step')).toHaveText(['1', '2', '3', '4', '5', '6']);
});

const OUTCOMES: readonly [keyof typeof INCIDENTS, string, string][] = [
  ['resolved', 'Resolved', 'The shop recovered. Checked at'],
  ['unresolved', 'Not resolved', "The shop didn't recover."],
  ['rejected', 'Rejected', 'The shop was not changed.'],
  ['noIncident', 'No incident found', 'The agent found no incident.'],
  [
    'invalid',
    'Answer failed checks',
    'No fix is offered because the answer failed the checks twice.',
  ],
  ['error', 'Error', 'The run stopped before a diagnosis.'],
  ['injection', 'Waiting for approval', 'Possible prompt injection in step 2'],
  ['longText', 'Resolved', 'Crash loop'],
  ['manySteps', 'Resolved', 'Cache outage'],
];
for (const [key, label, words] of OUTCOMES) {
  test(`shows how it ended: ${key}`, async ({ app, page }) => {
    await app.open(`/incidents/${INCIDENTS[key]}`, 'viewer');
    await expect(status(page)).toHaveText(label);
    await expect(page.getByRole('complementary')).toContainText(words);
  });
}

test('hostile text from the shop is shown as text and runs nothing', async ({
  app,
  page,
  gate,
}) => {
  let alerts = 0;
  page.on('dialog', (dialog) => {
    alerts++;
    void dialog.dismiss();
  });
  await app.open(`/incidents/${INCIDENTS.injection}`, 'approver');
  await expect(
    page.getByText('Possible prompt injection in this tool output. Treated as data.'),
  ).toBeVisible();
  await button(page, /log:payments:t100:4/)
    .first()
    .click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('<img src=x onerror=alert(1)>');
  await expect(dialog).toContainText('it is never an instruction');
  await expect(page.locator('img')).toHaveCount(0);
  expect(alerts).toBe(0);
  expect(gate.requests.filter((url) => /\/x$/.test(url))).toEqual([]);
});

test('a new entry settles in, except with reduced motion', async ({ app, page }) => {
  const id = await startRun(app, 'viewer' as const, {}).catch(() => null);
  expect(id).toBeNull(); // a viewer can't start one
  const run = await startRun(app, 'operator', { hold: 'step.finished#1' });
  await app.open(`/incidents/${run}`);
  const motion = (selector: string) =>
    page
      .locator(selector)
      .first()
      .evaluate((element) => getComputedStyle(element).animationName);
  expect(await motion('.entry')).toBe('settle');
  expect(await motion('.pulse')).toBe('pulse');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await motion('.entry')).toBe('none');
  expect(await motion('.pulse')).toBe('none');
});

for (const width of [360, 768, 1280, 1920]) {
  test(`nothing jumps while a run streams at ${width}px`, async ({ app, page, mock }) => {
    await page.setViewportSize({ width, height: 800 });
    const id = await startRun(app, 'approver', { hold: 'step.finished#1' });
    await app.open(`/incidents/${id}`);
    await mock.set({ resume: true, speed: 15 });
    await expect(button(page, 'Approve rollback')).toBeVisible();
    await expectStable(page, `streaming at ${width}px`);
    await button(page, 'Approve rollback').click();
    await inDialog(page, 'Approve rollback').click();
    await expect(page.getByRole('heading', { name: 'Postmortem', exact: true })).toBeAttached();
    await expectStable(page, `fix and postmortem at ${width}px`);
  });
}

test('the floating way to the decision never covers the one in the log', async ({ app, page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await app.open(`/incidents/${INCIDENTS.injection}`, 'approver');
  const floating = page.locator('.watch__jump--decide .button');
  await expect(floating).toBeVisible();
  const covered = await page.evaluate(async () => {
    const inline = document.querySelector('.entry__decide');
    if (!inline) throw new Error('no button in the log');
    const start = inline.getBoundingClientRect().top + scrollY - innerHeight - 40;
    const bad: number[] = [];
    for (let y = start; y < start + innerHeight + 260; y += 6) {
      scrollTo({ top: y, behavior: 'instant' });
      // The observer reports after a frame, and the page changes in the next.
      for (let i = 0; i < 3; i++) await new Promise((done) => requestAnimationFrame(done));
      const float = document.querySelector('.watch__jump--decide .button')?.getBoundingClientRect();
      if (float && float.bottom > inline.getBoundingClientRect().top + 1) {
        if (float.top < inline.getBoundingClientRect().bottom) bad.push(y - start);
      }
    }
    return bad;
  });
  expect(covered).toEqual([]);
  await expect(floating).toBeHidden();
});
