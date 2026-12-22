import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { EmptyState } from '../../shared/empty-state';
import { ErrorPanel } from '../../shared/error-panel';
import { ScrollRegion } from '../../shared/scroll-region';
import { StatusPill } from '../../shared/status-pill';
import { ShopStore } from './shop-store';
import { formatMoment } from './words';

/** Every investigation so far, newest first. A long list scrolls inside the panel. */
@Component({
  selector: 'app-incidents-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EmptyState, ErrorPanel, RouterLink, ScrollRegion, StatusPill],
  template: `
    <section class="panel" aria-labelledby="incidents-title">
      <h2 class="panel__title" id="incidents-title">Incidents</h2>
      @if (store.incidents.value(); as incidents) {
        @if (incidents.length === 0) {
          <app-empty-state>
            <p>No incidents yet. When an alert fires, start an investigation from it.</p>
          </app-empty-state>
        } @else {
          <app-scroll-region class="incident-scroll" label="Incidents, newest first">
            <ul class="plain-list rows">
              @for (incident of incidents; track incident.id) {
                <li class="incident-row">
                  <a class="incident-row__title wrap" [routerLink]="['/incidents', incident.id]">{{
                    incident.title
                  }}</a>
                  <div class="cluster">
                    <app-status-pill [status]="incident.status" />
                    <time class="incident-row__time num" [attr.datetime]="incident.opened_at">{{
                      moment(incident.opened_at)
                    }}</time>
                  </div>
                </li>
              }
            </ul>
          </app-scroll-region>
        }
      } @else if (store.incidents.problem(); as problem) {
        <app-error-panel [problem]="problem" (retry)="store.incidents.load()" />
      }
    </section>
  `,
})
export class IncidentsPanel {
  protected readonly store = inject(ShopStore);

  protected moment(iso: string): string {
    return formatMoment(iso);
  }
}
