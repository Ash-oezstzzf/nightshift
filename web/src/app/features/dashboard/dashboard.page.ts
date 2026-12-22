import { ChangeDetectionStrategy, Component, computed, inject, viewChild } from '@angular/core';
import type { ProblemCode } from '../../core/api-problem';
import { ConnectionService } from '../../core/connection.service';
import { EmptyState } from '../../shared/empty-state';
import { ErrorPanel } from '../../shared/error-panel';
import { AlertsPanel } from './alerts-panel';
import { AuditPanel } from './audit-panel';
import { ChangeList } from './change-list';
import { DashboardSkeleton } from './dashboard-skeleton';
import { IncidentsPanel } from './incidents-panel';
import { ReportPanel } from './report-panel';
import { ServiceMap } from './service-map';
import { ShopControls } from './shop-controls';
import { ShopStore } from './shop-store';
import { alertCount, healthSummary } from './words';

/** After these answers another page opens. */
const LEAVING: readonly ProblemCode[] = ['unauthenticated', 'password_change_required'];

/** The shop: what runs, what fires, what was investigated, and the controls to break it. */
@Component({
  selector: 'app-dashboard-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AlertsPanel,
    AuditPanel,
    ChangeList,
    DashboardSkeleton,
    EmptyState,
    ErrorPanel,
    IncidentsPanel,
    ReportPanel,
    ServiceMap,
    ShopControls,
  ],
  providers: [ShopStore],
  template: `
    <div class="page">
      <div class="shop-head">
        <h1>The shop</h1>
        <p class="shop-head__summary">{{ summary() }}</p>
        @if (hasAlerts()) {
          <button
            type="button"
            class="button button--secondary shop-head__jump"
            (click)="toAlerts()"
          >
            Go to the alerts
          </button>
        }
      </div>
      @if (problem(); as problem) {
        <app-error-panel [problem]="problem" (retry)="store.restart()" />
      }
      @if (!store.ready()) {
        <app-dashboard-skeleton />
      } @else if (store.shop.value(); as shop) {
        <div class="shop">
          <app-service-map class="shop__map" [shop]="shop" />
          <div class="shop__side">
            <app-alerts-panel />
            <app-report-panel />
            <app-incidents-panel />
            <app-shop-controls />
          </div>
          <div class="shop__log">
            <section class="panel" aria-labelledby="changes-title">
              <h2 class="panel__title" id="changes-title">Recent changes</h2>
              @if (shop.recent_changes.length > 0) {
                <app-change-list [changes]="shop.recent_changes" />
              } @else {
                <app-empty-state><p>Nothing was changed recently.</p></app-empty-state>
              }
            </section>
            <app-audit-panel />
          </div>
        </div>
      } @else if (connection.offline()) {
        <app-empty-state><p>The shop appears here when the server is back.</p></app-empty-state>
      }
    </div>
  `,
})
export class DashboardPage {
  protected readonly store = inject(ShopStore);
  protected readonly connection = inject(ConnectionService);
  private readonly alerts = viewChild(AlertsPanel);

  /**
   * Offline has its own banner above the page, with the same way to try again. Without a session the
   * sign-in page is about to open and says so, and so does the page for a temporary password. And while the page loads, a panel would push it down.
   */
  protected readonly problem = computed(() => {
    const problem = this.store.shop.problem();
    if (!problem || !this.store.ready() || LEAVING.includes(problem.code)) return null;
    return problem.code === 'offline' && this.connection.offline() ? null : problem;
  });
  protected readonly hasAlerts = computed(
    () => this.store.ready() && (this.store.shop.value()?.alerts.length ?? 0) > 0,
  );
  protected readonly summary = computed(() => {
    const shop = this.store.shop.value();
    if (!this.store.ready()) return 'Reading the state of the shop...';
    if (!shop) return 'The state of the shop is unknown.';
    const scenario = this.store.scenarios.value()?.find((s) => s.id === shop.scenario_id);
    return [
      healthSummary(shop),
      alertCount(shop),
      ...(scenario ? [`Scenario: ${scenario.title}.`] : []),
    ].join(' ');
  });

  protected toAlerts(): void {
    this.alerts()?.focus();
  }
}
