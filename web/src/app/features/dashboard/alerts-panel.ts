import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { plural, type ApiProblem } from '../../core/api-problem';
import type { Alert } from '../../core/api-types';
import { tickToClock } from '../../core/time';
import { EmptyState } from '../../shared/empty-state';
import { ErrorPanel } from '../../shared/error-panel';
import { StatusPill } from '../../shared/status-pill';
import { BlockedReason } from './blocked-reason';
import { ShopStore } from './shop-store';

/** What fires right now, the most serious first, each with its way into an investigation. */
@Component({
  selector: 'app-alerts-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BlockedReason, EmptyState, ErrorPanel, StatusPill],
  template: `
    <section class="panel" aria-labelledby="alerts-title">
      <h2 class="panel__title" id="alerts-title" tabindex="-1" #title>Firing alerts</h2>
      <div class="stack">
        @if (alerts().length === 0) {
          <app-empty-state><p>All quiet. No alerts are firing.</p></app-empty-state>
        } @else {
          @if (reason(); as text) {
            <app-blocked-reason id="alerts-reason" [text]="text" [running]="store.running()" />
          }
          @if (problem(); as problem) {
            <app-error-panel [problem]="problem" [retryLabel]="null" />
          }
          <ul class="plain-list rows">
            @for (alert of alerts(); track alert.id; let first = $first) {
              <li class="alert">
                <div class="alert__text">
                  <app-status-pill [status]="alert.severity" />
                  <p class="alert__summary wrap">{{ alert.summary }}</p>
                  <p class="alert__since">{{ since(alert) }}</p>
                </div>
                <button
                  type="button"
                  class="button alert__action"
                  [class]="first ? 'button--primary' : 'button--secondary'"
                  [disabled]="reason() !== null"
                  [attr.aria-disabled]="store.starting() !== null ? true : null"
                  [attr.aria-describedby]="reason() ? 'alerts-reason' : null"
                  (click)="investigate(alert)"
                >
                  {{ store.starting() === alert.id ? 'Starting...' : 'Investigate' }}
                  <span class="visually-hidden">{{ alert.summary }}</span>
                </button>
              </li>
            }
          </ul>
        }
      </div>
    </section>
  `,
})
export class AlertsPanel {
  protected readonly store = inject(ShopStore);
  private readonly title = viewChild.required<ElementRef<HTMLElement>>('title');
  protected readonly problem = signal<ApiProblem | null>(null);
  protected readonly reason = this.store.investigateBlocked;
  protected readonly alerts = computed(() =>
    [...(this.store.shop.value()?.alerts ?? [])].sort(
      (a, b) =>
        Number(b.severity === 'critical') - Number(a.severity === 'critical') ||
        a.started_tick - b.started_tick,
    ),
  );

  /** For the page's "Go to the alerts". */
  focus(): void {
    const title = this.title().nativeElement;
    title.focus({ preventScroll: true });
    title.scrollIntoView?.({ block: 'start' });
  }

  protected since(alert: Alert): string {
    const minutes = (this.store.shop.value()?.tick ?? alert.started_tick) - alert.started_tick;
    const start = `Since ${tickToClock(alert.started_tick)}`;
    return minutes > 0 ? `${start}, for ${plural(minutes, 'minute')}` : start;
  }

  protected async investigate(alert: Alert): Promise<void> {
    if (this.store.starting()) return;
    this.problem.set(null);
    this.problem.set(await this.store.investigate({ alert_id: alert.id }));
  }
}
