import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  computed,
  inject,
  signal,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { ApiClient } from '../../core/api-client';
import type { ApiProblem } from '../../core/api-problem';
import { ErrorPanel } from '../../shared/error-panel';
import { type ErrorTexts, errorText, focusFirstInvalid } from '../forms/form-errors';
import { ShopStore } from './shop-store';
import { alertCount } from './words';

const ERRORS: ErrorTexts = { required: 'Pick a scenario first.' };

/** Replaces the shop with a prepared situation. */
@Component({
  selector: 'app-scenario-control',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorPanel, ReactiveFormsModule],
  template: `
    <section aria-labelledby="scenario-title">
      <form class="stack stack--tight" novalidate [formGroup]="form" (ngSubmit)="submit()">
        <h3 id="scenario-title">Load a scenario</h3>
        @if (store.scenarios.value(); as scenarios) {
          <div class="field">
            <label class="field__label" for="scenario">Scenario</label>
            <select
              id="scenario"
              class="input"
              formControlName="id"
              aria-required="true"
              [attr.aria-invalid]="error() ? true : null"
              [attr.aria-describedby]="error() ? 'scenario-error scenario-hint' : 'scenario-hint'"
            >
              <option value="">Pick a scenario</option>
              @for (scenario of scenarios; track scenario.id) {
                <option [value]="scenario.id">{{ scenario.title }}</option>
              }
            </select>
            @if (error(); as text) {
              <p id="scenario-error" class="field__error">{{ text }}</p>
            }
            <p id="scenario-hint" class="field__hint scenario__hint">
              {{ picked()?.description ?? 'A scenario replaces the shop as it is now.' }}
            </p>
          </div>
          @if (problem(); as problem) {
            <app-error-panel [problem]="problem" [retryLabel]="null" />
          }
          <button
            type="submit"
            class="button button--secondary action"
            [disabled]="store.blocked() !== null"
            [attr.aria-disabled]="store.changing() ? true : null"
          >
            {{ store.changing() === 'scenario' ? 'Loading...' : 'Load scenario' }}
          </button>
        } @else if (store.scenarios.problem(); as problem) {
          <app-error-panel [problem]="problem" (retry)="store.scenarios.load()" />
        }
      </form>
    </section>
  `,
})
export class ScenarioControl {
  protected readonly store = inject(ShopStore);
  private readonly api = inject(ApiClient);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly form = new FormGroup({
    id: new FormControl('', { nonNullable: true, validators: Validators.required }),
  });
  private readonly id = toSignal(this.form.controls.id.valueChanges, { initialValue: '' });
  protected readonly picked = computed(
    () => this.store.scenarios.value()?.find((scenario) => scenario.id === this.id()) ?? null,
  );
  protected readonly problem = signal<ApiProblem | null>(null);
  private readonly submitted = signal(false);

  protected error(): string | null {
    return errorText(this.form.controls.id, ERRORS, this.submitted());
  }

  protected async submit(): Promise<void> {
    if (this.store.changing()) return;
    this.submitted.set(true);
    this.problem.set(null);
    const scenario = this.picked();
    if (!scenario) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    this.problem.set(
      await this.store.change(
        'scenario',
        () => this.api.resetShop({ scenario_id: scenario.id }),
        (state) => `Loaded "${scenario.title}". ${alertCount(state)}`,
      ),
    );
  }
}
