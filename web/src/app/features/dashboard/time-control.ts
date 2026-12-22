import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { ApiClient } from '../../core/api-client';
import { type ApiProblem, plural } from '../../core/api-problem';
import { ErrorPanel } from '../../shared/error-panel';
import { ShopStore } from './shop-store';
import { alertCount } from './words';

/** Moves the simulated clock. Time in the shop stands still otherwise. */
@Component({
  selector: 'app-time-control',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorPanel],
  template: `
    <section class="stack stack--tight" aria-labelledby="time-title">
      <h3 id="time-title">Advance the time</h3>
      <p class="field__hint num">{{ hint() }}</p>
      <div class="time-steps">
        @for (step of steps; track step) {
          <button
            type="button"
            class="button button--secondary"
            [disabled]="store.blocked() !== null"
            [attr.aria-disabled]="store.changing() ? true : null"
            (click)="advance(step)"
          >
            <span class="visually-hidden">Advance </span>{{ minutes(step) }}
          </button>
        }
      </div>
      @if (problem(); as problem) {
        <app-error-panel
          [problem]="problem"
          [retryLabel]="null"
          [action]="problem.code === 'wrong_state' ? 'Reset the shop or load a scenario.' : null"
        />
      }
    </section>
  `,
})
export class TimeControl {
  protected readonly store = inject(ShopStore);
  private readonly api = inject(ApiClient);
  protected readonly steps = [1, 5, 10] as const;
  protected readonly problem = signal<ApiProblem | null>(null);
  protected readonly hint = computed(
    () =>
      `It is ${this.store.shop.value()?.clock ?? 'unknown'} in the shop, and time stands still until you move it.`,
  );

  protected minutes(step: number): string {
    return plural(step, 'minute');
  }

  protected async advance(ticks: number): Promise<void> {
    if (this.store.changing()) return;
    this.problem.set(null);
    this.problem.set(
      await this.store.change(
        'advance',
        () => this.api.advance(ticks),
        (state) => `It is now ${state.clock}. ${alertCount(state)}`,
      ),
    );
  }
}
