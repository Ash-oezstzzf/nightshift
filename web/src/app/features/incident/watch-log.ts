import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  type OnInit,
  afterNextRender,
  afterRenderEffect,
  computed,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import type { IncidentSource } from '../../core/incident-source';
import { formatElapsed } from '../../core/time';
import { Icon } from '../../shared/icon';
import { StatusPill } from '../../shared/status-pill';
import { currentActivity, logEntries } from './log-entries';
import { LogStep } from './log-step';

/** This close below the screen counts as on it: a floating button would cover the last entry. */
const NEAR = '0px 0px 76px 0px';
/** The same, and anywhere above the screen: whoever reads on below the log has nothing to jump to. */
const NEAR_OR_PAST = '1000000px 0px 76px 0px';

/**
 * The investigation as a watch log. A finished incident shows its log in full; one that still runs keeps
 * it in a box beside the decision (wide screens), and follows it while the reader is at the end.
 */
@Component({
  selector: 'app-watch-log',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, LogStep, StatusPill],
  template: `
    <section class="panel watch" aria-labelledby="watch-title">
      <div class="watch__head">
        <h2 class="panel__title" id="watch-title">Watch log</h2>
        <p class="entry__soft">Reasons are written by the agent.</p>
      </div>
      <!-- Focusable so that the keyboard can scroll it. -->
      <div
        #scroller
        class="watch__entries"
        [class.watch__entries--boxed]="running"
        [attr.role]="running ? 'region' : null"
        [attr.tabindex]="running ? 0 : null"
        [attr.aria-label]="running ? 'Watch log entries' : null"
      >
        <ol class="log" [class.log--still]="paused()">
          @for (entry of entries(); track entry.key) {
            <li class="entry" tabindex="-1">
              <span class="entry__time num">{{ time(entry.atMs) }}</span>
              @if (entry.type === 'step') {
                <span class="entry__marker entry__marker--step num" aria-hidden="true">{{
                  entry.number
                }}</span>
                <app-log-step
                  class="entry__body"
                  [step]="entry"
                  (evidence)="evidence.emit($event)"
                />
              } @else {
                <span class="entry__marker" [class]="'entry__marker--' + entry.tone">
                  <app-icon [name]="entry.icon" />
                </span>
                <div class="entry__body">
                  <h3 class="entry__title">{{ entry.title }}</h3>
                  @for (line of entry.lines; track $index) {
                    <p class="wrap">{{ line }}</p>
                  }
                  @if (entry.quote) {
                    <blockquote class="quote wrap">{{ entry.quote }}</blockquote>
                  }
                  @if (entry.alerts?.length) {
                    <ul class="plain-list entry__alerts">
                      @for (alert of entry.alerts; track alert.id) {
                        <li>
                          <app-status-pill [status]="alert.severity" />
                          <span class="wrap">{{ alert.summary }}</span>
                        </li>
                      }
                    </ul>
                  }
                  @if (entry.waiting) {
                    <button
                      type="button"
                      class="button button--secondary entry__decide"
                      (click)="decide.emit()"
                    >
                      Go to the decision
                    </button>
                  }
                </div>
              }
            </li>
          }
          @for (now of activity(); track now.key) {
            <li class="entry entry--now" aria-hidden="true">
              <span class="entry__time num">{{ time(source().elapsedMs()) }}</span>
              <span class="entry__marker"><span class="pulse"></span></span>
              <p class="entry__body entry__activity">{{ now.text }}</p>
            </li>
          }
        </ol>
        <div class="watch__end" #end></div>
      </div>
      @if (behind()) {
        <div class="watch__jump">
          <button type="button" class="button button--secondary" (click)="jump()">
            <app-icon name="more" />
            Jump to latest
          </button>
        </div>
      } @else if (decisionBelow()) {
        <div class="watch__jump watch__jump--decide">
          <button type="button" class="button button--secondary" (click)="decide.emit()">
            Go to the decision
          </button>
        </div>
      }
    </section>
  `,
})
export class WatchLog implements OnInit {
  readonly source = input.required<IncidentSource>();
  /** An evidence ID to open. */
  readonly evidence = output<string>();
  /** The person wants to go to the decision. */
  readonly decide = output();

  private readonly scroller = viewChild.required<ElementRef<HTMLElement>>('scroller');
  private readonly end = viewChild.required<ElementRef<HTMLElement>>('end');

  protected readonly entries = computed(() => logEntries(this.source()));
  /** The last line, or none. It is a new line after every entry, so the old one never slides down. */
  protected readonly activity = computed(() => {
    const text = currentActivity(this.source());
    return text === null ? [] : [{ key: `${this.entries().length} ${text}`, text }];
  });
  protected readonly paused = computed(() => this.source().replay?.state() === 'paused');

  /** Whether the end of the log is on screen, or nearly. */
  private readonly atEnd = signal(false);
  /** Whether the reader has come to the end of the log, or is already below it. */
  private readonly reached = signal(false);
  private readonly measured = signal(false);
  /** Offered only while something more is coming; a waiting decision has its own button. */
  protected readonly behind = computed(
    () =>
      this.measured() &&
      !this.reached() &&
      !this.source().progress().closed &&
      this.source().status() !== 'awaiting_approval' &&
      this.source().status() !== 'rejected',
  );

  /** The decision is waiting and its entry is not on screen. Shown on phones only. */
  protected readonly decisionBelow = computed(
    () => this.measured() && !this.reached() && this.source().status() === 'awaiting_approval',
  );

  /** Fixed when the log first shows, so that nothing changes shape when the run ends. */
  protected running = true;

  constructor() {
    const destroyed = inject(DestroyRef);
    afterNextRender(() => {
      // A box starts at its latest entry. Without a box this does nothing: the page stays at its top.
      const box = this.scroller().nativeElement;
      if (this.running) box.scrollTop = box.scrollHeight;
      const watch = (rootMargin: string, report: (seen: boolean) => void): void => {
        const observer = new IntersectionObserver(
          (seen) => report(seen.at(-1)?.isIntersecting ?? false),
          { rootMargin },
        );
        observer.observe(this.end().nativeElement);
        destroyed.onDestroy(() => observer.disconnect());
      };
      watch(NEAR, (seen) => this.atEnd.set(seen));
      watch(NEAR_OR_PAST, (seen) => {
        this.reached.set(seen);
        this.measured.set(true);
      });
    });
    // Runs after the new entry is in the page and before the observer sees that it moved the end.
    afterRenderEffect(() => {
      this.entries();
      this.activity();
      if (untracked(this.atEnd)) this.end().nativeElement.scrollIntoView({ block: 'nearest' });
    });
  }

  ngOnInit(): void {
    this.running = !this.source().progress().closed;
  }

  protected time(ms: number): string {
    return formatElapsed(ms);
  }

  protected jump(): void {
    // The button goes away, so focus moves to what it leads to.
    const last = [...this.scroller().nativeElement.querySelectorAll<HTMLElement>('.entry')].at(-1);
    last?.focus({ preventScroll: true });
    this.end().nativeElement.scrollIntoView({ block: 'nearest' });
  }
}
