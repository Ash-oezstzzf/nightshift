import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  type AbstractControl,
  FormControl,
  FormGroup,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import { ApiClient } from '../../core/api-client';
import type { ApiProblem } from '../../core/api-problem';
import type { FaultParamValue, FaultRequest, FaultTypeInfo, ParamDef } from '../../core/api-types';
import { tickToClock } from '../../core/time';
import { ErrorPanel } from '../../shared/error-panel';
import {
  type ErrorTexts,
  applyServerErrors,
  errorText,
  focusFirstInvalid,
  wholeNumber,
} from '../forms/form-errors';
import { ShopStore } from './shop-store';
import { humanize } from './words';

const MAX_DELAY = 120;
/** The server's rule for versions. */
const VERSION = /^v\d+\.\d+\.\d+$/;

const DELAY_TEXT = `Enter a whole number from 0 to ${MAX_DELAY}.`;
const ERRORS = {
  type: { required: 'Pick a fault.' },
  target: { required: 'Pick a target.' },
  delay: { required: DELAY_TEXT, whole: DELAY_TEXT, min: DELAY_TEXT, max: DELAY_TEXT },
} satisfies Record<string, ErrorTexts>;

/** One field built from a parameter's definition. */
interface ParamField {
  def: ParamDef;
  id: string;
  label: string;
  hint: string;
  control: FormControl<number | string | null>;
  errors: ErrorTexts;
}

function paramField(def: ParamDef): ParamField {
  const id = `fault-${def.name}`;
  const label = humanize(def.name);
  const base = { def, id, label };
  if (def.type !== 'number') {
    return {
      ...base,
      hint: `${def.description}.`,
      control: new FormControl<number | string | null>(
        def.default ?? '',
        def.type === 'string' ? Validators.pattern(VERSION) : null,
      ),
      errors: { pattern: 'Write it like v1.2.3, or leave it empty.' },
    };
  }
  const range =
    def.min !== null && def.max !== null
      ? `from ${def.min} to ${def.max}`
      : def.min !== null
        ? `of at least ${def.min}`
        : def.max !== null
          ? `of at most ${def.max}`
          : '';
  const text = `Enter a number${range ? ` ${range}` : ''}.`;
  return {
    ...base,
    hint: `${def.description}${range ? `, ${range}` : ''}.`,
    control: new FormControl<number | string | null>(def.default, [
      Validators.required,
      ...(def.min === null ? [] : [Validators.min(def.min)]),
      ...(def.max === null ? [] : [Validators.max(def.max)]),
    ]),
    errors: { required: text, min: text, max: text },
  };
}

/** Breaks something. The targets and parameters come from the server's list of fault types. */
@Component({
  selector: 'app-fault-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorPanel, ReactiveFormsModule],
  template: `
    <section aria-labelledby="fault-title">
      <form class="stack" novalidate [formGroup]="form" (ngSubmit)="submit()">
        <h3 id="fault-title">Inject a fault</h3>
        @if (store.faultTypes.value(); as types) {
          <div class="field">
            <label class="field__label" for="fault-type">Fault</label>
            <select
              id="fault-type"
              class="input"
              formControlName="type"
              aria-required="true"
              [attr.aria-invalid]="typeError() ? true : null"
              [attr.aria-describedby]="typeError() ? 'fault-type-error' : null"
            >
              <option value="">Pick a fault</option>
              @for (type of types; track type.type) {
                <option [value]="type.type">{{ type.title }}</option>
              }
            </select>
            @if (typeError(); as text) {
              <p id="fault-type-error" class="field__error">{{ text }}</p>
            }
          </div>
          @if (picked(); as type) {
            <div class="field">
              <label class="field__label" for="fault-target">Target</label>
              <select
                id="fault-target"
                class="input"
                formControlName="target"
                aria-required="true"
                [attr.aria-invalid]="targetError() ? true : null"
                [attr.aria-describedby]="targetError() ? 'fault-target-error' : null"
              >
                <option value="">Pick a target</option>
                @for (target of type.targets; track target) {
                  <option [value]="target">{{ target }}</option>
                }
              </select>
              @if (targetError(); as text) {
                <p id="fault-target-error" class="field__error">{{ text }}</p>
              }
            </div>
            @for (field of params(); track field) {
              <div class="field">
                <label class="field__label" [for]="field.id">{{ field.label }}</label>
                @switch (field.def.type) {
                  @case ('number') {
                    <input
                      type="number"
                      class="input num"
                      step="any"
                      inputmode="decimal"
                      aria-required="true"
                      [id]="field.id"
                      [formControl]="field.control"
                      [attr.min]="field.def.min"
                      [attr.max]="field.def.max"
                      [attr.aria-invalid]="paramError(field) ? true : null"
                      [attr.aria-describedby]="describedBy(field)"
                    />
                  }
                  @case ('flag') {
                    <select
                      class="input"
                      [id]="field.id"
                      [formControl]="field.control"
                      [attr.aria-invalid]="paramError(field) ? true : null"
                      [attr.aria-describedby]="describedBy(field)"
                    >
                      <option value="">The target's own flag</option>
                      @for (option of field.def.options ?? []; track option) {
                        <option [value]="option">{{ option }}</option>
                      }
                    </select>
                  }
                  @default {
                    <input
                      type="text"
                      class="input mono"
                      autocomplete="off"
                      autocapitalize="none"
                      spellcheck="false"
                      [id]="field.id"
                      [formControl]="field.control"
                      [attr.aria-invalid]="paramError(field) ? true : null"
                      [attr.aria-describedby]="describedBy(field)"
                    />
                  }
                }
                @if (paramError(field); as text) {
                  <!-- In place of the hint, whose range it repeats, so nothing moves. -->
                  <p class="field__error" [id]="field.id + '-error'">{{ text }}</p>
                } @else {
                  <p class="field__hint" [id]="field.id + '-hint'">{{ field.hint }}</p>
                }
              </div>
            }
            <div class="field">
              <label class="field__label" for="fault-delay">Delay in minutes</label>
              <input
                id="fault-delay"
                type="number"
                class="input num"
                min="0"
                step="1"
                inputmode="numeric"
                aria-required="true"
                formControlName="delay"
                [attr.max]="maxDelay"
                [attr.aria-invalid]="delayError() ? true : null"
                [attr.aria-describedby]="delayError() ? 'fault-delay-error' : 'fault-delay-hint'"
              />
              @if (delayError(); as text) {
                <p id="fault-delay-error" class="field__error">{{ text }}</p>
              } @else {
                <p id="fault-delay-hint" class="field__hint">
                  Shop time to wait before it starts, from 0 to {{ maxDelay }}.
                </p>
              }
            </div>
          }
          @if (problem(); as problem) {
            <app-error-panel
              [problem]="problem"
              [retryLabel]="null"
              [action]="leftover().length > 0 ? leftover().join(' ') : null"
            />
          }
          <p class="field__hint num">{{ hint() }}</p>
          <button
            type="submit"
            class="button button--secondary action"
            [disabled]="store.blocked() !== null"
            [attr.aria-disabled]="store.changing() ? true : null"
          >
            {{ store.changing() === 'fault' ? 'Injecting...' : 'Inject fault' }}
          </button>
        } @else if (store.faultTypes.problem(); as problem) {
          <app-error-panel [problem]="problem" (retry)="store.faultTypes.load()" />
        }
      </form>
    </section>
  `,
})
export class FaultForm {
  protected readonly store = inject(ShopStore);
  private readonly api = inject(ApiClient);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  protected readonly maxDelay = MAX_DELAY;

  protected readonly form = new FormGroup({
    type: new FormControl('', { nonNullable: true, validators: Validators.required }),
    target: new FormControl('', { nonNullable: true, validators: Validators.required }),
    delay: new FormControl<number | null>(0, [
      Validators.required,
      Validators.min(0),
      Validators.max(MAX_DELAY),
      wholeNumber,
    ]),
  });
  protected readonly picked = signal<FaultTypeInfo | null>(null);
  protected readonly params = signal<readonly ParamField[]>([]);
  protected readonly problem = signal<ApiProblem | null>(null);
  /** Field errors that match no field here. */
  protected readonly leftover = signal<readonly string[]>([]);
  private readonly submitted = signal(false);
  private readonly injected = signal<string | null>(null);
  protected readonly hint = computed(
    () => this.injected() ?? 'A fault shows after you advance the time.',
  );

  constructor() {
    this.form.controls.type.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe((type) => this.pick(type));
  }

  protected typeError(): string | null {
    return errorText(this.form.controls.type, ERRORS.type, this.submitted());
  }

  protected targetError(): string | null {
    return errorText(this.form.controls.target, ERRORS.target, this.submitted());
  }

  protected delayError(): string | null {
    return errorText(this.form.controls.delay, ERRORS.delay, this.submitted());
  }

  protected paramError(field: ParamField): string | null {
    return errorText(field.control, field.errors, this.submitted());
  }

  protected describedBy(field: ParamField): string {
    return this.paramError(field) ? `${field.id}-error` : `${field.id}-hint`;
  }

  protected async submit(): Promise<void> {
    if (this.store.changing()) return;
    this.submitted.set(true);
    this.problem.set(null);
    this.leftover.set([]);
    const type = this.picked();
    if (!type || this.invalid()) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    const body = this.request(type);
    const start = tickToClock((this.store.shop.value()?.tick ?? 0) + 1 + (body.delay_ticks ?? 0));
    const done = `${type.title} on ${body.target} starts at ${start}. Advance the time to see it.`;
    const problem = await this.store.change(
      'fault',
      () => this.api.injectFault(body),
      () => done,
    );
    if (problem) {
      this.refuse(problem);
      return;
    }
    this.injected.set(done);
    this.submitted.set(false);
  }

  /** Another fault has other targets and other parameters, each with its own default. */
  private pick(name: string): void {
    const type = this.store.faultTypes.value()?.find((t) => t.type === name) ?? null;
    this.picked.set(type);
    this.params.set((type?.params ?? []).map(paramField));
    this.submitted.set(false);
    this.problem.set(null);
    this.injected.set(null);
    const target = this.form.controls.target;
    const [only, ...others] = type?.targets ?? [];
    if (only !== undefined && others.length === 0) target.setValue(only);
    else if (!type?.targets.includes(target.value)) target.reset();
  }

  private invalid(): boolean {
    return this.form.invalid || this.params().some((field) => field.control.invalid);
  }

  private request(type: FaultTypeInfo): FaultRequest {
    const params: Record<string, FaultParamValue> = {};
    for (const { def, control } of this.params()) {
      if (control.value !== null && control.value !== '') params[def.name] = control.value;
    }
    const { target, delay } = this.form.getRawValue();
    return { type: type.type, target, params, delay_ticks: delay ?? 0 };
  }

  private refuse(problem: ApiProblem): void {
    const { type, target, delay } = this.form.controls;
    const controls: Record<string, AbstractControl> = { type, target, delay_ticks: delay };
    for (const field of this.params()) controls[`params.${field.def.name}`] = field.control;
    const leftover = applyServerErrors(problem, controls);
    this.leftover.set(leftover);
    if (leftover.length > 0 || !this.invalid()) this.problem.set(problem);
    if (this.invalid()) focusFirstInvalid(this.host, this.injector);
  }
}
