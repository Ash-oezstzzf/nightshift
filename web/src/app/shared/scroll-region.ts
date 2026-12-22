import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

/** A rounded size can be a pixel off; that is not more to see. */
const SLACK = 1;

/**
 * Content that scrolls in its own box. While there is more to see, the edge where it goes on fades, and the
 * keyboard can reach the box to scroll it. The size limits belong on `.your-class > .scroll-region__box`.
 */
@Component({
  selector: 'app-scroll-region',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'scroll-region',
    '[class.scroll-region--more-below]': 'below()',
    '[class.scroll-region--more-aside]': 'aside()',
    '[style.--scrollbar-bottom.px]': 'barBottom()',
    '[style.--scrollbar-end.px]': 'barEnd()',
  },
  template: `
    <div
      #box
      class="scroll-region__box"
      role="region"
      [attr.aria-label]="label()"
      [attr.tabindex]="scrolls() ? 0 : null"
      (scroll)="measure()"
    >
      <div #content class="scroll-region__content"><ng-content /></div>
    </div>
  `,
})
export class ScrollRegion {
  /** What is in it, for screen readers. */
  readonly label = input.required<string>();

  private readonly box = viewChild.required<ElementRef<HTMLElement>>('box');
  private readonly content = viewChild.required<ElementRef<HTMLElement>>('content');

  protected readonly below = signal(false);
  protected readonly aside = signal(false);
  /** Room for the scroll bars, which the fades leave free. */
  protected readonly barBottom = signal(0);
  protected readonly barEnd = signal(0);
  private readonly tall = signal(false);
  private readonly wide = signal(false);
  protected readonly scrolls = computed(() => this.tall() || this.wide());

  constructor() {
    const destroyRef = inject(DestroyRef);
    afterNextRender(() => {
      this.measure();
      if (typeof ResizeObserver === 'undefined') return;
      const observer = new ResizeObserver(() => this.measure());
      observer.observe(this.box().nativeElement);
      observer.observe(this.content().nativeElement);
      destroyRef.onDestroy(() => observer.disconnect());
    });
  }

  protected measure(): void {
    const box = this.box().nativeElement;
    const down = box.scrollHeight - box.clientHeight;
    const across = box.scrollWidth - box.clientWidth;
    this.tall.set(down > SLACK);
    this.wide.set(across > SLACK);
    this.below.set(down - box.scrollTop > SLACK);
    this.aside.set(across - box.scrollLeft > SLACK);
    this.barBottom.set(box.offsetHeight - box.clientHeight);
    this.barEnd.set(box.offsetWidth - box.clientWidth);
  }
}
