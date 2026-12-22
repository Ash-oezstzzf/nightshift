import { type Locator, type Page, expect } from '@playwright/test';

/** Whether the focused element, or what stands in for it, shows a focus ring at least 3px wide. */
async function focusIsVisible(page: Page): Promise<string | null> {
  return page.evaluate(() => {
    const active = document.activeElement;
    if (!active || active === document.body) return null;
    const ring = (style: CSSStyleDeclaration): boolean =>
      style.outlineStyle !== 'none' && Number.parseFloat(style.outlineWidth) >= 3;
    const next = active.nextElementSibling;
    const shown =
      ring(getComputedStyle(active)) ||
      ring(getComputedStyle(active, '::after')) ||
      (active instanceof HTMLInputElement && next !== null && ring(getComputedStyle(next)));
    return shown ? null : `${active.localName}.${active.className}: ${active.textContent?.trim()}`;
  });
}

/** Presses Tab until `target` has the focus; every stop on the way must show where the focus is. */
export async function tabTo(page: Page, target: Locator, key = 'Tab'): Promise<void> {
  for (let i = 0; i < 150; i++) {
    await page.keyboard.press(key);
    expect(await focusIsVisible(page), 'visible focus').toBeNull();
    if (await target.evaluate((element) => element === document.activeElement)) return;
  }
  throw new Error(`Tab never reached ${String(target)}`);
}
