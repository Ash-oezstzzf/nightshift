import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import {
  FormControl,
  FormGroup,
  ReactiveFormsModule,
  type ValidationErrors,
  type ValidatorFn,
  Validators,
} from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AnnouncerService } from '../../core/announcer.service';
import { toProblem } from '../../core/api-client';
import { type ApiProblem, describeProblem, waitTime } from '../../core/api-problem';
import { AuthService } from '../../core/auth.service';
import { Banner } from '../../shared/banner';
import { Icon } from '../../shared/icon';
import {
  type ErrorTexts,
  applyServerErrors,
  errorText,
  focusFirstInvalid,
} from '../forms/form-errors';

/** The limits of POST /auth/password. The server also refuses common words. */
const MIN_PASSWORD = 12;
const MAX_PASSWORD = 128;
const DONE = 'Password changed. Your other sessions have ended.';

/** Counts characters like the server does, where one emoji is one character. */
const characters =
  (min: number, max: number): ValidatorFn =>
  (control): ValidationErrors | null => {
    const count = [...String(control.value ?? '')].length;
    if (count > max) return { long: true };
    return count > 0 && count < min ? { short: true } : null;
  };

type FieldName = 'current_password' | 'new_password' | 'again';

interface PasswordField {
  name: FieldName;
  label: string;
  autocomplete: 'current-password' | 'new-password';
  errors: ErrorTexts;
}

const TOO_LONG = `Passwords have at most ${MAX_PASSWORD} characters.`;

const FIELDS: readonly PasswordField[] = [
  {
    name: 'current_password',
    label: 'Current password',
    autocomplete: 'current-password',
    errors: { required: 'Enter your current password.', long: TOO_LONG },
  },
  {
    name: 'new_password',
    label: 'New password',
    autocomplete: 'new-password',
    errors: {
      required: 'Enter a new password.',
      short: `Use at least ${MIN_PASSWORD} characters.`,
      long: TOO_LONG,
      same: 'Choose a password that differs from the current one.',
    },
  },
  {
    name: 'again',
    label: 'New password again',
    autocomplete: 'new-password',
    errors: {
      required: 'Enter the new password again.',
      different: 'This does not match the new password.',
    },
  },
];

/** Replaces one's own password. After signing in with a temporary one, no Live page opens before this. */
@Component({
  selector: 'app-password-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Banner, Icon, ReactiveFormsModule, RouterLink],
  template: `
    <div class="page">
      <div class="password-head">
        @if (!temporary) {
          <a class="button button--quiet password-head__back" routerLink="/">
            <app-icon name="back" />
            Shop
          </a>
        }
        <h1>{{ temporary ? 'Choose your own password' : 'Change password' }}</h1>
      </div>
      @if (temporary) {
        <app-banner tone="warn">
          Your password is temporary. Choose your own, then you can go on.
        </app-banner>
      }
      <div class="sign-in__columns">
        <form class="panel sign-in__form" novalidate [formGroup]="form" (ngSubmit)="submit()">
          <!-- For password managers: whose password this is. -->
          <input type="text" autocomplete="username" readonly hidden [value]="username()" />
          @for (field of fields; track field.name) {
            <div class="field">
              <label class="field__label" [for]="field.name">{{ field.label }}</label>
              <div class="password">
                <input
                  class="input"
                  [id]="field.name"
                  [type]="shown() === field.name ? 'text' : 'password'"
                  [formControlName]="field.name"
                  [attr.autocomplete]="field.autocomplete"
                  autocapitalize="none"
                  spellcheck="false"
                  aria-required="true"
                  [attr.aria-invalid]="error(field) ? true : null"
                  [attr.aria-describedby]="description(field)"
                />
                <button
                  type="button"
                  class="button button--quiet password__toggle"
                  [attr.aria-controls]="field.name"
                  (click)="toggle(field.name)"
                >
                  {{ shown() === field.name ? 'Hide' : 'Show'
                  }}<span class="visually-hidden"> {{ field.label.toLowerCase() }}</span>
                </button>
              </div>
              @if (error(field); as text) {
                <p class="field__error" [id]="field.name + '-error'">{{ text }}</p>
              }
              @if (field.name === 'new_password') {
                <p id="new_password-hint" class="field__hint">
                  Use {{ min }} to {{ max }} characters. Common words, your username and numbers
                  alone are too easy to guess.
                </p>
              }
            </div>
          }
          <button
            type="submit"
            class="button button--primary"
            [attr.aria-disabled]="busy() ? true : null"
          >
            {{ busy() ? 'Changing password...' : 'Change password' }}
          </button>
          <!-- The message takes the place of the hint, so nothing moves when it arrives. -->
          <div class="sign-in__message">
            @if (problem()) {
              <p #message class="sign-in__problem" role="alert" tabindex="-1">
                <app-icon name="bad" />
                <span>{{ problemText() }}</span>
              </p>
            } @else if (done()) {
              <p class="sign-in__done">
                <app-icon name="ok" />
                <span>{{ doneText }}</span>
              </p>
            } @else {
              <p class="field__hint">
                You stay signed in here. Your sessions in other browsers end.
              </p>
            }
          </div>
        </form>
        @if (temporary) {
          <section class="sign-in__about" aria-labelledby="later-title">
            <h2 id="later-title">Not now?</h2>
            <p>
              Sign out and come back later: the temporary password still works then. Recorded runs
              are open without it.
            </p>
            <a class="button button--secondary" routerLink="/replays">Watch a recorded run</a>
          </section>
        }
      </div>
    </div>
  `,
})
export class PasswordPage {
  private readonly auth = inject(AuthService);
  private readonly announcer = inject(AnnouncerService);
  private readonly router = inject(Router);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly message = viewChild<ElementRef<HTMLElement>>('message');

  protected readonly fields = FIELDS;
  protected readonly min = MIN_PASSWORD;
  protected readonly max = MAX_PASSWORD;
  protected readonly doneText = DONE;
  /** Why the person is here. It stays as it was while the next page opens. */
  protected readonly temporary = this.auth.mustChangePassword();
  protected readonly username = computed(() => this.auth.user()?.username ?? '');

  protected readonly form = new FormGroup({
    current_password: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, characters(1, MAX_PASSWORD)],
    }),
    new_password: new FormControl('', {
      nonNullable: true,
      validators: [
        Validators.required,
        characters(MIN_PASSWORD, MAX_PASSWORD),
        (control) => (control.value === this.value('current_password') ? { same: true } : null),
      ],
    }),
    again: new FormControl('', {
      nonNullable: true,
      validators: [
        Validators.required,
        (control) => (control.value === this.value('new_password') ? null : { different: true }),
      ],
    }),
  });

  /** The one password that can be read right now. */
  protected readonly shown = signal<FieldName | null>(null);
  protected readonly busy = signal(false);
  protected readonly done = signal(false);
  protected readonly problem = signal<ApiProblem | null>(null);
  private readonly submitted = signal(false);
  protected readonly problemText = computed(() => {
    const problem = this.problem();
    if (!problem) return '';
    if (problem.code === 'rate_limited') {
      return `Too many attempts. Wait ${waitTime(problem)}, then try again.`;
    }
    if (problem.code === 'internal' && problem.status === 503) return problem.message;
    const { what, action } = describeProblem(problem);
    return `${what} ${action}`;
  });

  constructor() {
    const { current_password, new_password, again } = this.form.controls;
    // Each field is compared with the one before it.
    current_password.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe(() => new_password.updateValueAndValidity());
    new_password.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe(() => again.updateValueAndValidity());
  }

  protected error(field: PasswordField): string | null {
    return errorText(this.form.controls[field.name], field.errors, this.submitted());
  }

  protected description(field: PasswordField): string | null {
    const ids = [
      ...(this.error(field) ? [`${field.name}-error`] : []),
      ...(field.name === 'new_password' ? ['new_password-hint'] : []),
    ];
    return ids.length > 0 ? ids.join(' ') : null;
  }

  protected toggle(name: FieldName): void {
    this.shown.update((shown) => (shown === name ? null : name));
  }

  protected async submit(): Promise<void> {
    if (this.busy()) return;
    this.submitted.set(true);
    this.done.set(false);
    this.problem.set(null);
    if (this.form.invalid) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    this.busy.set(true);
    this.shown.set(null);
    try {
      await this.auth.changePassword(this.value('current_password'), this.value('new_password'));
      if (this.temporary) await this.router.navigateByUrl(this.auth.takeReturnUrl());
      else this.finish();
      this.announcer.announce(DONE);
    } catch (error) {
      this.fail(toProblem(error));
    } finally {
      this.busy.set(false);
    }
  }

  private finish(): void {
    this.form.reset();
    this.submitted.set(false);
    this.done.set(true);
  }

  private fail(problem: ApiProblem): void {
    if (problem.code === 'unauthenticated') return; // the sign-in page opens and says so
    applyServerErrors(problem, this.form.controls);
    if (this.form.invalid) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    this.problem.set(problem);
    afterNextRender(() => this.message()?.nativeElement.focus(), { injector: this.injector });
  }

  private value(name: FieldName): string {
    // The validators first run while the form is being made.
    return (this.form as typeof this.form | undefined)?.controls[name].value ?? '';
  }
}
