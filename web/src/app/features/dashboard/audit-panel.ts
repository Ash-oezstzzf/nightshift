import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import type { AuditEntry } from '../../core/api-types';
import { EmptyState } from '../../shared/empty-state';
import { ErrorPanel } from '../../shared/error-panel';
import { Icon, type IconName } from '../../shared/icon';
import type { Tone } from '../../shared/labels';
import { ScrollRegion } from '../../shared/scroll-region';
import { BlockedReason } from './blocked-reason';
import { ShopStore } from './shop-store';
import { formatMoment } from './words';

const OUTCOMES: Readonly<
  Record<AuditEntry['outcome'], { label: string; icon: IconName; tone: Tone }>
> = {
  success: { label: 'Done', icon: 'ok', tone: 'ok' },
  failure: { label: 'Failed', icon: 'bad', tone: 'bad' },
  denied: { label: 'Denied', icon: 'warn', tone: 'warn' },
};

/** Who did what, newest first. Only approvers can read it, so for others it is not even requested. */
@Component({
  selector: 'app-audit-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BlockedReason, EmptyState, ErrorPanel, Icon, ScrollRegion],
  template: `
    <section class="panel" aria-labelledby="audit-title">
      <h2 class="panel__title" id="audit-title">Audit log</h2>
      @if (!store.canAudit()) {
        <app-blocked-reason text="Only approvers can read the audit log." />
      } @else if (store.audit.value(); as entries) {
        @if (entries.length === 0) {
          <app-empty-state><p>Nothing is recorded yet.</p></app-empty-state>
        } @else {
          <app-scroll-region class="audit" label="Audit log entries, newest first">
            <table class="table">
              <thead>
                <tr>
                  <th scope="col">Time</th>
                  <th scope="col">Who</th>
                  <th scope="col">Action</th>
                  <th scope="col">Target</th>
                  <th scope="col">Result</th>
                </tr>
              </thead>
              <tbody>
                @for (entry of entries; track entry.seq) {
                  <tr>
                    <td class="audit__time num">
                      <time [attr.datetime]="entry.at">{{ moment(entry.at) }}</time>
                    </td>
                    <td class="audit__who">{{ entry.actor }} ({{ entry.role }})</td>
                    <td class="audit__text mono">{{ entry.action }}</td>
                    <td class="audit__text mono">
                      @if (entry.target) {
                        {{ entry.target }}
                      } @else {
                        <span class="audit__none">None</span>
                      }
                    </td>
                    <td>
                      <span class="pill" [class]="'pill--' + outcomes[entry.outcome].tone">
                        <app-icon [name]="outcomes[entry.outcome].icon" />
                        {{ outcomes[entry.outcome].label }}
                      </span>
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </app-scroll-region>
        }
      } @else if (store.audit.problem(); as problem) {
        <app-error-panel [problem]="problem" (retry)="store.audit.load()" />
      }
    </section>
  `,
})
export class AuditPanel {
  protected readonly store = inject(ShopStore);
  protected readonly outcomes = OUTCOMES;

  protected moment(iso: string): string {
    return formatMoment(iso, true);
  }
}
