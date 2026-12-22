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
import type { ApiProblem } from '../../core/api-problem';
import { ErrorPanel } from '../../shared/error-panel';
import {
  type ErrorTexts,
  applyServerErrors,
  errorText,
  focusFirstInvalid,
  notBlank,
  printable,
} from '../forms/form-errors';
import { BlockedReason } from './blocked-reason';
import { ShopStore } from './shop-store';

const MAX_NOTE = 500;
const NOTE_ERRORS: ErrorTexts = {
  required: 'Describe the problem first.',
  maxlength: `Keep it to ${MAX_NOTE} characters.`,
  printable: 'Remove the control characters. Letters, digits, signs and new lines are fine.',
};

/** Starts an investigation from a person's words, when something is wrong but no alert fires. */
@Component({
  selector: 'app-report-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BlockedReason, ErrorPanel, ReactiveFormsModule],
  template: `
    <section class="panel" aria-labelledby="report-title">
      <h2 class="panel__title" id="report-title">Report a problem</h2>
      <form class="stack" novalidate [formGroup]="form" (ngSubmit)="submit()">
        <div class="field">
          <label class="field__label" for="note">What looks wrong?</label>
          <textarea
            id="note"
            class="input"
            rows="3"
            formControlName="note"
            aria-required="true"
            [attr.aria-invalid]="error() ? true : null"
            [attr.aria-describedby]="
              locked ? 'report-reason' : error() ? 'note-error note-hint' : 'note-hint'
            "
          ></textarea>
          @if (error(); as text) {
            <p id="note-error" class="field__error">{{ text }}</p>
          }
          <p id="note-hint" class="field__hint report__hint">
            <span>The agent starts from your words.</span>
            <span class="num">{{ length() }} of {{ maxNote }}</span>
          </p>
        </div>
        @if (reason(); as text) {
          <app-blocked-reason id="report-reason" [text]="text" [running]="store.running()" />
        }
        @if (problem(); as problem) {
          <app-error-panel [problem]="problem" [retryLabel]="null" />
        }
        <button
          type="submit"
          class="button button--secondary action"
          [disabled]="reason() !== null"
          [attr.aria-disabled]="store.starting() !== null ? true : null"
          [attr.aria-describedby]="reason() ? 'report-reason' : null"
        >
          {{ store.starting() === 'note' ? 'Starting...' : 'Start investigation' }}
        </button>
      </form>
    </section>
  `,
})
export class ReportPanel {
  protected readonly store = inject(ShopStore);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly maxNote = MAX_NOTE;
  protected readonly form = new FormGroup({
    note: new FormControl('', {
      nonNullable: true,
      validators: [notBlank, Validators.maxLength(MAX_NOTE), printable],
    }),
  });
  private readonly note = toSignal(this.form.controls.note.valueChanges, { initialValue: '' });
  protected readonly length = computed(() => this.note().length);
  protected readonly reason = this.store.investigateBlocked;
  /** The role never allows it, so there is nothing to write either. */
  protected readonly locked = this.store.roleText('start investigations') !== null;
  /** A refusal that belongs to no field. */
  protected readonly problem = signal<ApiProblem | null>(null);
  private readonly submitted = signal(false);

  constructor() {
    if (this.locked) this.form.disable();
  }

  protected error(): string | null {
    return errorText(this.form.controls.note, NOTE_ERRORS, this.submitted());
  }

  protected async submit(): Promise<void> {
    if (this.store.starting()) return;
    this.submitted.set(true);
    this.problem.set(null);
    if (this.form.invalid) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    const problem = await this.store.investigate({ note: this.form.controls.note.value.trim() });
    if (!problem) return;
    applyServerErrors(problem, this.form.controls);
    if (this.form.invalid) focusFirstInvalid(this.host, this.injector);
    else this.problem.set(problem);
  }
}
