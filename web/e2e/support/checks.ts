import AxeBuilder from '@axe-core/playwright';
import { type Page, expect } from '@playwright/test';

/** Lets a change of theme reach the screen: buttons fade their background for a moment. */
export async function settled(page: Page): Promise<void> {
  await page.evaluate(async () => {
    const frame = (): Promise<unknown> => new Promise((done) => requestAnimationFrame(done));
    await frame();
    await frame();
    const finite = document
      .getAnimations()
      .filter((a) => a.effect?.getComputedTiming().endTime !== Infinity);
    await Promise.allSettled(finite.map((animation) => animation.finished));
    await frame();
  });
}

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

/** No WCAG 2.0 or 2.1 A or AA violation anywhere on the page. No rule is left out. */
export async function expectAccessible(page: Page, where: string): Promise<void> {
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const found = violations.flatMap(({ id, help, nodes }) =>
    nodes.map((node) => `${id} (${help}): ${node.target.join(' ')}: ${node.failureSummary}`),
  );
  expect(found, `axe: ${where}`).toEqual([]);
}

/** The layout shift so far that no input caused, with what moved. */
export async function layoutShift(page: Page): Promise<{ total: number; what: string[] }> {
  const shifts = await page.evaluate(
    () => (window as unknown as { __shifts: { value: number; what: string }[] }).__shifts,
  );
  return {
    total: shifts.reduce((sum, shift) => sum + shift.value, 0),
    what: shifts.map((shift) => `${shift.value.toFixed(4)} ${shift.what}`),
  };
}

export async function expectStable(page: Page, where: string): Promise<void> {
  const { total, what } = await layoutShift(page);
  expect(total, `layout shift: ${where}\n${what.join('\n')}`).toBeLessThan(0.05);
}

/**
 * Looks at every piece of text and every control on the page: nothing sticks out of the page or of the
 * box it is in, no text is cut off or lies on other text, and controls are large enough to touch.
 */
export async function layoutProblems(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const problems: string[] = [];
    const root = document.documentElement;
    if (root.scrollWidth > root.clientWidth) {
      problems.push(`The page is ${root.scrollWidth}px wide in a ${root.clientWidth}px window`);
    }

    interface Box {
      left: number;
      top: number;
      right: number;
      bottom: number;
    }
    const cut = (a: Box, b: Box): Box => ({
      left: Math.max(a.left, b.left),
      top: Math.max(a.top, b.top),
      right: Math.min(a.right, b.right),
      bottom: Math.min(a.bottom, b.bottom),
    });
    const hasArea = (box: Box): boolean => box.right - box.left > 0.5 && box.bottom - box.top > 0.5;
    const name = (element: Element): string =>
      `${element.localName}${[...element.classList].map((c) => `.${c}`).join('')}`;

    const dialog = document.querySelector('dialog[open]');
    const menu = document.querySelector('.header__actions--open');
    const menuOpen = menu !== null && getComputedStyle(menu).position === 'absolute';
    const scope: Element = dialog ?? document.body;
    /** Text for screen readers only is cut to nothing on purpose. */
    const forEyes = (element: Element): boolean => {
      if (!element.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
        return false;
      if (element.closest('.skip-link:not(:focus)')) return false;
      for (let e: Element | null = element; e && e !== document.body; e = e.parentElement) {
        const box = e.getBoundingClientRect();
        const style = getComputedStyle(e);
        if (box.width <= 1.5 && box.height <= 1.5 && style.overflow === 'hidden') return false;
      }
      return true;
    };

    const texts: { box: Box; text: string; floats: boolean; owner: Element }[] = [];
    const walker = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent?.trim() ?? '';
      const owner = node.parentElement;
      if (!text || !owner || !forEyes(owner) || owner.closest('option, script, noscript')) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const floats =
        owner.closest('.watch__jump') !== null || (menuOpen && !!owner.closest('.header__actions'));
      const label = `"${text.slice(0, 40)}" in ${name(owner)}`;
      for (const rect of range.getClientRects()) {
        let box: Box = { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom };
        if (!hasArea(box)) continue;
        let inScroller = false;
        // Out of the flow (a menu, a dialog): it is meant to lie outside the boxes around it.
        let detached = false;
        for (let e: Element | null = owner; e; e = e.parentElement) {
          const style = getComputedStyle(e);
          const outer = e.getBoundingClientRect();
          const inner: Box = {
            left: outer.left + e.clientLeft,
            top: outer.top + e.clientTop,
            right: outer.right - Number.parseFloat(style.borderRightWidth),
            bottom: outer.bottom - Number.parseFloat(style.borderBottomWidth),
          };
          const scrollsX = ['auto', 'scroll'].includes(style.overflowX);
          const scrollsY = ['auto', 'scroll'].includes(style.overflowY);
          if (scrollsX || scrollsY) {
            // Out of view until someone scrolls there.
            box = cut(box, inner);
            inScroller = true;
            if (e.localName === 'dialog') break;
            continue;
          }
          const clips = style.overflowX !== 'visible' || style.overflowY !== 'visible';
          if (detached && !clips) continue;
          if (e.localName === 'dialog') break;
          if (style.position === 'absolute' || style.position === 'fixed') detached = true;
          if (style.display === 'inline' || style.display === 'contents') continue;
          const visibleBox =
            clips ||
            Number.parseFloat(style.borderLeftWidth) > 0 ||
            style.backgroundColor !== 'rgba(0, 0, 0, 0)';
          if (!visibleBox || !hasArea(box)) continue;
          if (box.left < inner.left - 1 || box.right > inner.right + 1) {
            problems.push(`${label} sticks out sideways of ${name(e)}`);
          }
          // Glyph boxes are taller than tight lines; half a line of slack is not a cut.
          const slack = (box.bottom - box.top) * 0.3;
          if (box.top < inner.top - slack || box.bottom > inner.bottom + slack) {
            problems.push(`${label} sticks out above or below ${name(e)}`);
          }
        }
        if (!inScroller && (box.left < -1 || box.right > root.clientWidth + 1)) {
          problems.push(`${label} runs off the page`);
        }
        if (hasArea(box)) texts.push({ box, text: label, floats, owner });
      }
    }
    for (let i = 0; i < texts.length; i++) {
      for (let j = i + 1; j < texts.length; j++) {
        const [a, b] = [texts[i], texts[j]];
        if (!a || !b || a.floats || b.floats) continue;
        const both = cut(a.box, b.box);
        const height = Math.min(a.box.bottom - a.box.top, b.box.bottom - b.box.top);
        if (both.right - both.left > 1.5 && both.bottom - both.top > height * 0.35) {
          problems.push(`${a.text} lies on ${b.text}`);
        }
      }
    }

    // Controls: 44px where a finger is likely, 36px in dense desktop layouts.
    const least = innerWidth < 1280 ? 44 : 36;
    for (const control of scope.querySelectorAll('button, a[href], input, select, textarea')) {
      if (!forEyes(control)) continue;
      if (dialog === null && menuOpen && !control.closest('.header')) continue;
      const style = getComputedStyle(control);
      // Links inside sentences are as high as the line (WCAG makes the same exception).
      if (control.localName === 'a' && style.display === 'inline' && control.closest('p')) continue;
      const box = control.getBoundingClientRect();
      const after = getComputedStyle(control, '::after');
      const covers = after.position === 'absolute' && after.content !== 'none';
      const height = Math.max(box.height, covers ? Number.parseFloat(after.height) : 0);
      const width = Math.max(box.width, covers ? Number.parseFloat(after.width) : 0);
      if (height < least - 0.5 || width < least - 0.5) {
        const label = control.textContent?.trim().slice(0, 30) || control.id;
        problems.push(
          `${name(control)} "${label}" is only ${Math.round(width)} by ${Math.round(height)}px`,
        );
      }
    }
    return [...new Set(problems)];
  });
}

export async function expectCleanLayout(page: Page, where: string): Promise<void> {
  expect(await layoutProblems(page), `layout: ${where}`).toEqual([]);
}
