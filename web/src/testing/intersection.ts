import { type Mock, vi } from 'vitest';

/** jsdom does no layout: a stand-in the test tells whether the watched element is on screen. */
export class FakeIntersectionObserver {
  static instances: FakeIntersectionObserver[] = [];
  readonly report: IntersectionObserverCallback;
  /** Whether the area it watches reaches far above the screen. */
  readonly tall: boolean;

  constructor(report: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    this.report = report;
    this.tall = parseInt(options?.rootMargin ?? '0', 10) > 0;
    FakeIntersectionObserver.instances.push(this);
  }

  observe(): void {
    // Reports only what the test says.
  }

  disconnect(): void {
    FakeIntersectionObserver.instances = FakeIntersectionObserver.instances.filter(
      (observer) => observer !== this,
    );
  }

  /** The watched element is on screen, or below it. */
  static show(isIntersecting: boolean): void {
    this.tell(() => isIntersecting);
  }

  /** The watched element is above the screen. */
  static showAbove(): void {
    this.tell((observer) => observer.tall);
  }

  private static tell(seen: (observer: FakeIntersectionObserver) => boolean): void {
    for (const observer of this.instances) {
      const isIntersecting = seen(observer);
      observer.report([{ isIntersecting } as IntersectionObserverEntry], observer as never);
    }
  }
}

/** Adds what the watch log needs to follow its end. Returns the spy on `scrollIntoView`. */
export function installScrolling(): Mock {
  FakeIntersectionObserver.instances = [];
  vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver);
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  return scroll;
}
