import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { ApiClient } from '../../core/api-client';
import { type ApiProblem, describeProblem } from '../../core/api-problem';
import { ConfirmDialog } from '../../shared/confirm-dialog';
import { BlockedReason } from './blocked-reason';
import { FaultForm } from './fault-form';
import { ScenarioControl } from './scenario-control';
import { ShopStore } from './shop-store';
import { TimeControl } from './time-control';
import { awaitingApproval, healthSummary } from './words';

/** Everything an operator can do to the simulated shop. Other roles read why it isn't there. */
@Component({
  selector: 'app-shop-controls',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BlockedReason, ConfirmDialog, FaultForm, ScenarioControl, TimeControl],
  template: `
    <section class="panel" aria-labelledby="controls-title">
      <h2 class="panel__title" id="controls-title">Shop controls</h2>
      @if (roleText(); as text) {
        <app-blocked-reason [text]="text" />
      } @else {
        @if (store.blocked(); as text) {
          <app-blocked-reason class="controls__reason" [text]="text" [running]="store.running()" />
        }
        <div class="controls">
          <div class="controls__group">
            <app-time-control />
            <app-scenario-control />
            <section class="stack stack--tight" aria-labelledby="reset-title">
              <h3 id="reset-title">Reset the shop</h3>
              <p class="field__hint">Back to a healthy shop at 09:00, without any fault.</p>
              <button
                type="button"
                class="button button--danger action"
                [disabled]="store.blocked() !== null"
                [attr.aria-disabled]="store.changing() ? true : null"
                (click)="ask()"
              >
                Reset shop
              </button>
            </section>
          </div>
          <app-fault-form class="controls__group" />
        </div>
        <app-confirm-dialog
          [open]="confirming()"
          title="Reset the shop?"
          confirmLabel="Reset shop"
          tone="danger"
          [busy]="store.changing() === 'reset'"
          [error]="error()"
          (confirmed)="reset()"
          (cancelled)="confirming.set(false)"
        >
          <p>
            The shop starts again, healthy, at 09:00. Its alerts, changes and faults are cleared.
            Incidents and the audit log stay.
          </p>
          @if (waiting()) {
            <p>An incident waits for approval. Its fix can't run on the new shop.</p>
          }
        </app-confirm-dialog>
      }
    </section>
  `,
})
export class ShopControls {
  protected readonly store = inject(ShopStore);
  private readonly api = inject(ApiClient);
  protected readonly roleText = computed(() => this.store.roleText('change the shop'));
  protected readonly waiting = computed(() => awaitingApproval(this.store.incidents.value()));
  protected readonly confirming = signal(false);
  private readonly problem = signal<ApiProblem | null>(null);
  protected readonly error = computed(() => {
    const problem = this.problem();
    if (!problem) return null;
    const { what, action } = describeProblem(problem);
    return `${what} ${action}`;
  });

  protected ask(): void {
    if (this.store.changing()) return;
    this.problem.set(null);
    this.confirming.set(true);
  }

  protected async reset(): Promise<void> {
    this.problem.set(null);
    const problem = await this.store.change(
      'reset',
      () => this.api.resetShop(),
      (state) => `The shop is reset. ${healthSummary(state)}`,
    );
    this.problem.set(problem);
    if (!problem) this.confirming.set(false);
  }
}
