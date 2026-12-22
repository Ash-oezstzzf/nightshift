import { tabTo } from './support/keyboard';
import { PASSWORD, expect, test } from './support/test';
import { button } from './support/views';

for (const width of [360, 1280]) {
  test(`the whole job by keyboard at ${width}px`, async ({ page, mock }) => {
    await page.setViewportSize({ width, height: 800 });
    await mock.set({ state: 'healthy' });
    const { keyboard } = page;

    // Sign in.
    await page.goto('/sign-in');
    await tabTo(page, page.getByRole('link', { name: 'Skip to the main content' }));
    await keyboard.press('Enter');
    await expect(page.getByRole('main')).toBeFocused();
    await tabTo(page, page.getByLabel('Username'));
    await keyboard.type('ash');
    await tabTo(page, page.getByLabel('Password', { exact: true }));
    await keyboard.type(PASSWORD);
    await keyboard.press('Enter');
    await expect(page.getByText('All quiet. No alerts are firing.')).toBeVisible();
    await expect(page.getByRole('main')).toBeFocused();

    // Break something.
    await tabTo(page, page.getByLabel('Fault', { exact: true }));
    await keyboard.type('Bad deploy');
    await tabTo(page, page.getByLabel('Target'));
    await keyboard.type('checkout');
    await tabTo(page, button(page, 'Inject fault'));
    await keyboard.press('Enter');
    await expect(
      page.getByRole('main').getByText('Bad deploy on checkout starts at'),
    ).toBeVisible();
    await tabTo(page, button(page, 'Advance 5 minutes'), 'Shift+Tab');
    await keyboard.press('Space');

    // Investigate, and look at the evidence.
    const investigate = button(page, /^Investigate/);
    await expect(investigate).toBeVisible();
    await tabTo(page, investigate, 'Shift+Tab');
    await keyboard.press('Enter');
    await expect(page.getByRole('main')).toBeFocused();
    const approve = button(page, 'Approve rollback');
    await expect(approve).toBeVisible();
    const chip = button(page, /change:deploy:checkout:v2\.3\.1/).first();
    await tabTo(page, chip);
    await keyboard.press('Enter');
    const evidence = page.getByRole('dialog');
    await expect(evidence).toContainText('"from_version": "v2.3.0"');
    await expect(evidence.getByRole('button', { name: 'Close' })).toBeFocused();
    // The focus stays in the dialog, and the data can be scrolled by key.
    await tabTo(page, evidence.locator('pre'), 'Shift+Tab');
    await keyboard.press('Escape');
    await expect(evidence).toBeHidden();
    await expect(chip).toBeFocused();

    // Decide.
    await tabTo(page, approve);
    await keyboard.press('Enter');
    const question = page.getByRole('dialog', {
      name: 'Run rollback_deploy on checkout to v2.3.0?',
    });
    await expect(question.getByRole('button', { name: 'Cancel' })).toBeFocused();
    await tabTo(page, question.getByRole('button', { name: 'Approve rollback' }));
    await keyboard.press('Enter');
    await expect(question).toBeHidden();
    await expect(page.locator('#fix-title')).toBeFocused();

    // Read what came of it.
    await expect(page.getByRole('heading', { name: 'Postmortem', exact: true })).toBeVisible();
    await tabTo(page, button(page, 'Copy as Markdown'));
    await expect(button(page, 'Copy as Markdown')).toBeInViewport();
  });
}

test('the menu on a phone opens, closes with Escape and gives focus back', async ({
  app,
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await app.open('/', 'viewer');
  const menu = button(page, 'Menu');
  await tabTo(page, menu);
  await expect(button(page, 'Sign out')).toBeHidden();
  await page.keyboard.press('Enter');
  await expect(menu).toHaveAttribute('aria-expanded', 'true');
  await tabTo(page, button(page, 'Sign out'));
  await page.keyboard.press('Escape');
  await expect(button(page, 'Sign out')).toBeHidden();
  await expect(menu).toBeFocused();
});
