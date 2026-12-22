import { ChangeDetectionStrategy, Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { ScrollRegion } from './scroll-region';

@Component({
  selector: 'app-host',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ScrollRegion],
  template: `<app-scroll-region label="Entries"><p>Text</p></app-scroll-region>`,
})
class Host {}

describe('ScrollRegion', () => {
  let resized: () => void = () => undefined;
  const disconnect = vi.fn();
  let fixture: ComponentFixture<Host>;

  beforeEach(() => {
    disconnect.mockReset();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: () => void) {
          resized = callback;
        }
        observe = vi.fn();
        disconnect = disconnect;
      },
    );
    fixture = TestBed.createComponent(Host);
  });
  afterEach(() => vi.unstubAllGlobals());

  const host = (): HTMLElement =>
    (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('app-scroll-region')!;
  const box = (): HTMLElement => host().querySelector<HTMLElement>('[role="region"]')!;
  /** jsdom has no layout, so the sizes are told. */
  async function size(sizes: Record<string, number>): Promise<void> {
    for (const [name, value] of Object.entries(sizes)) {
      Object.defineProperty(box(), name, { configurable: true, value });
    }
    resized();
    await fixture.whenStable();
  }

  it('is a named region, and no stop for the keyboard while everything fits', async () => {
    await fixture.whenStable();
    expect(box().getAttribute('aria-label')).toBe('Entries');
    expect(box().hasAttribute('tabindex')).toBe(false);
    expect(host().className).toBe('scroll-region');
  });

  it('marks the edges where it goes on, until the end is reached', async () => {
    await fixture.whenStable();
    await size({ scrollHeight: 500, clientHeight: 200, scrollWidth: 400, clientWidth: 300 });
    expect(box().tabIndex).toBe(0);
    expect(host().classList).toContain('scroll-region--more-below');
    expect(host().classList).toContain('scroll-region--more-aside');

    box().scrollTop = 300;
    box().scrollLeft = 99.5;
    box().dispatchEvent(new Event('scroll'));
    await fixture.whenStable();
    expect(host().className).toBe('scroll-region');
    expect(box().tabIndex).toBe(0);
    fixture.destroy();
    expect(disconnect).toHaveBeenCalled();
  });
});
