import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import type { RecoveryCheck, Verification } from '../../core/api-types';
import { tickToClock } from '../../core/time';
import { EvidenceList } from '../../shared/evidence-list';
import { Icon } from '../../shared/icon';
import { formatMetric, metricLabel } from '../../shared/labels';

/** Whether the shop recovered: every checked metric before and after the fix. */
@Component({
  selector: 'app-recovery-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EvidenceList, Icon],
  template: `
    <section class="panel" aria-labelledby="recovery-title">
      <h2 class="panel__title" id="recovery-title">Recovery check</h2>
      <div class="stack">
        <p class="verdict" [class]="verification().recovered ? 'verdict--ok' : 'verdict--bad'">
          <app-icon [name]="verification().recovered ? 'ok' : 'bad'" />
          <span>{{ verdict() }}</span>
        </p>
        <!-- The roles keep it a table for screen readers when a narrow screen stacks the cells. -->
        <table class="table recovery" role="table" aria-labelledby="recovery-title">
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader" scope="col">Metric</th>
              <th role="columnheader" scope="col">Before</th>
              <th role="columnheader" scope="col">After</th>
              <th role="columnheader" scope="col">Threshold</th>
              <th role="columnheader" scope="col">Result</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            @for (check of verification().checks; track $index) {
              <tr role="row">
                <th role="rowheader" scope="row">
                  <span class="recovery__service wrap">{{ check.service }}</span>
                  {{ metric(check) }}
                </th>
                <td role="cell" data-label="Before" class="num">{{ value(check, 'before') }}</td>
                <td role="cell" data-label="After" class="num">{{ value(check, 'after') }}</td>
                <td role="cell" data-label="Threshold" class="num">
                  {{ value(check, 'threshold') }}
                </td>
                <td role="cell">
                  <span class="verdict" [class]="check.ok ? 'verdict--ok' : 'verdict--bad'">
                    <app-icon [name]="check.ok ? 'ok' : 'bad'" />
                    <span>{{ check.ok ? 'OK' : 'Failed' }}</span>
                  </span>
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (verification().still_firing.length > 0) {
          <div class="stack stack--tight">
            <h3 class="part-title">Still firing</h3>
            <app-evidence-list
              [ids]="verification().still_firing"
              label="Alerts that are still firing"
              (activated)="evidence.emit($event)"
            />
          </div>
        }
      </div>
    </section>
  `,
})
export class RecoveryPanel {
  readonly verification = input.required<Verification>();
  readonly evidence = output<string>();

  protected readonly verdict = computed(() => {
    const { recovered, checked_at_tick: tick } = this.verification();
    return recovered
      ? `The shop recovered. Checked at ${tickToClock(tick)}.`
      : `The shop didn't recover. Checked at ${tickToClock(tick)}. The incident needs another look.`;
  });

  protected metric(check: RecoveryCheck): string {
    return metricLabel(check.metric);
  }

  protected value(check: RecoveryCheck, which: 'before' | 'after' | 'threshold'): string {
    return formatMetric(check.metric, check[which]);
  }
}
