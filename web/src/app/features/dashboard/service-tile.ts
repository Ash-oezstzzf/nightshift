import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { plural } from '../../core/api-problem';
import type { Alert, ServiceState } from '../../core/api-types';
import { Sparkline } from '../../shared/sparkline';
import { StatusPill } from '../../shared/status-pill';
import { KIND_LABELS, TILE_METRICS, isSerious, thresholdOf, tileValue } from './words';

/** One service. The name is the button; its hit area covers the whole tile. */
@Component({
  selector: 'app-service-tile',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sparkline, StatusPill],
  template: `
    <article class="tile" [class]="'tile--' + service().status">
      <div class="tile__row">
        <h3 class="tile__name">
          <button
            type="button"
            class="tile__open"
            aria-haspopup="dialog"
            (click)="opened.emit(service().name)"
          >
            {{ service().name }}
          </button>
        </h3>
        <span class="tile__soft">{{ kind() }}</span>
      </div>
      <app-status-pill [status]="service().status" />
      <p class="tile__row tile__soft">
        <span class="tile__version mono">{{ service().version }}</span>
        <span>{{ replicas() }}</span>
      </p>
      <dl class="tile__charts">
        @for (chart of charts(); track chart.metric) {
          <div class="tile__chart">
            <dt>{{ chart.label }}</dt>
            <dd>
              <app-sparkline
                [metric]="chart.metric"
                [values]="chart.values"
                [endTick]="tick()"
                [threshold]="chart.threshold"
                [tone]="tone()"
              />
              <!-- The chart's own label already says the value. -->
              <span class="tile__value num" aria-hidden="true">{{ chart.value }}</span>
            </dd>
          </div>
        }
      </dl>
    </article>
  `,
})
export class ServiceTile {
  readonly service = input.required<ServiceState>();
  readonly alerts = input.required<readonly Alert[]>();
  readonly tick = input.required<number>();
  /** Emits the service's name. */
  readonly opened = output<string>();

  protected readonly kind = computed(() => KIND_LABELS[this.service().kind]);
  protected readonly replicas = computed(() => plural(this.service().replicas, 'replica'));
  protected readonly tone = computed(() =>
    isSerious(this.service(), this.alerts()) ? 'bad' : 'warn',
  );
  protected readonly charts = computed(() => {
    const { name, spark, metrics } = this.service();
    return TILE_METRICS.filter(({ metric }) => spark[metric] !== undefined).map((chart) => ({
      ...chart,
      values: spark[chart.metric] ?? [],
      value: tileValue(chart.metric, metrics[chart.metric]),
      threshold: thresholdOf(chart.metric, name, this.alerts()),
    }));
  });
}
