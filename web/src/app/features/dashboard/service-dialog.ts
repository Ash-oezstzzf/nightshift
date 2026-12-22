import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { plural } from '../../core/api-problem';
import type { MetricName, SimState } from '../../core/api-types';
import { tickToClock } from '../../core/time';
import { formatMetric, metricLabel } from '../../shared/labels';
import { Modal } from '../../shared/modal';
import { Sparkline } from '../../shared/sparkline';
import { StatusPill } from '../../shared/status-pill';
import { ChangeList } from './change-list';
import { KIND_LABELS, isSerious, thresholdOf } from './words';

const ORDER: readonly MetricName[] = [
  'error_rate',
  'p99_ms',
  'p95_ms',
  'p50_ms',
  'rps',
  'queue_depth',
  'pool_util',
  'restarts',
];

/** Everything the shop reports about one service. It follows the shop while it is open. */
@Component({
  selector: 'app-service-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ChangeList, Modal, Sparkline, StatusPill],
  template: `
    <dialog
      class="dialog"
      aria-labelledby="service-title"
      [appModal]="service() !== null"
      (dismissed)="closed.emit()"
    >
      @if (service(); as service) {
        <div class="dialog__panel">
          <div class="cluster">
            <!-- Focus starts at the top, or a small screen would open the dialog at its end. -->
            <h2 class="dialog__title" id="service-title" tabindex="-1" data-initial-focus>
              {{ service.name }}
            </h2>
            <app-status-pill [status]="service.status" />
          </div>
          <p>
            {{ kinds[service.kind] }} running <span class="mono">{{ service.version }}</span> on
            {{ replicas(service.replicas) }}.
          </p>
          @if (alerts().length > 0) {
            <section class="stack stack--tight" aria-labelledby="service-alerts">
              <h3 id="service-alerts">Firing alerts</h3>
              <ul class="plain-list stack stack--tight">
                @for (alert of alerts(); track alert.id) {
                  <li class="cluster">
                    <app-status-pill [status]="alert.severity" />
                    <span class="wrap"
                      >{{ alert.summary }}, since {{ clock(alert.started_tick) }}</span
                    >
                  </li>
                }
              </ul>
            </section>
          }
          <section class="stack stack--tight" aria-labelledby="service-metrics">
            <h3 id="service-metrics">Metrics, last 30 minutes</h3>
            <dl class="metric-list">
              @for (row of metrics(); track row.metric) {
                <div class="metric-list__row">
                  <dt>{{ row.label }}</dt>
                  <dd class="metric-list__chart">
                    @if (row.values; as values) {
                      <app-sparkline
                        [metric]="row.metric"
                        [values]="values"
                        [endTick]="shop().tick"
                        [threshold]="row.threshold"
                        [tone]="tone()"
                      />
                    }
                  </dd>
                  <dd class="metric-list__value num">{{ row.value }}</dd>
                </div>
              }
            </dl>
          </section>
          <section class="stack stack--tight" aria-labelledby="service-changes">
            <h3 id="service-changes">Recent changes</h3>
            @if (changes().length > 0) {
              <app-change-list [changes]="changes()" />
            } @else {
              <p>Nothing was changed on this service recently.</p>
            }
          </section>
          <div class="dialog__actions">
            <button type="button" class="button button--secondary" (click)="closed.emit()">
              Close
            </button>
          </div>
        </div>
      }
    </dialog>
  `,
})
export class ServiceDialog {
  /** The service to show; null keeps the dialog closed. */
  readonly name = input.required<string | null>();
  readonly shop = input.required<SimState>();
  readonly closed = output();

  protected readonly kinds = KIND_LABELS;
  protected readonly clock = tickToClock;
  protected readonly service = computed(
    () => this.shop().services.find((service) => service.name === this.name()) ?? null,
  );
  protected readonly alerts = computed(() =>
    this.shop().alerts.filter((alert) => alert.service === this.name()),
  );
  protected readonly changes = computed(() =>
    this.shop().recent_changes.filter((change) => change.service === this.name()),
  );
  protected readonly tone = computed(() => {
    const service = this.service();
    return service && isSerious(service, this.alerts()) ? 'bad' : 'warn';
  });
  protected readonly metrics = computed(() => {
    const service = this.service();
    if (!service) return [];
    return ORDER.flatMap((metric) => {
      const value = service.metrics[metric];
      if (value === undefined) return [];
      return {
        metric,
        label: metricLabel(metric),
        value: formatMetric(metric, value),
        values: service.spark[metric] ?? null,
        threshold: thresholdOf(metric, service.name, this.alerts()),
      };
    });
  });

  protected replicas(count: number): string {
    return plural(count, 'replica');
  }
}
