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
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { toProblem } from '../../core/api-client';
import { type ApiProblem, describeProblem, plural } from '../../core/api-problem';
import { AuthService } from '../../core/auth.service';
import { ConnectionService } from '../../core/connection.service';
import { Banner } from '../../shared/banner';
import { Icon } from '../../shared/icon';
import {
  type ErrorTexts,
  applyServerErrors,
  errorText,
  focusFirstInvalid,
} from '../forms/form-errors';

/** The limits of POST /auth/login. */
const USERNAME = /^[a-z0-9._-]{1,64}$/;
const MAX_PASSWORD = 128;

const USERNAME_ERRORS: ErrorTexts = {
  required: 'Enter your username.',
  pattern:
    'Usernames have up to 64 lower-case letters, digits, dots, underscores and hyphens, without spaces.',
};
const PASSWORD_ERRORS: ErrorTexts = {
  required: 'Enter your password.',
  maxlength: `Passwords have at most ${MAX_PASSWORD} characters.`,
};

@Component({
  selector: 'app-sign-in-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Banner, Icon, ReactiveFormsModule, RouterLink],
  template: `
    <div class="page sign-in">
      <h1>Sign in</h1>
      @if (auth.notice(); as notice) {
        <app-banner tone="warn">{{ notice }}</app-banner>
      } @else if (unsure()) {
        <app-banner tone="warn">
          The server couldn't say whether you are already signed in. Sign in, or check again.
          <button bannerAction type="button" class="button button--secondary" (click)="recheck()">
            Check again
          </button>
        </app-banner>
      }
      <div class="sign-in__columns">
        <form class="panel sign-in__form" novalidate [formGroup]="form" (ngSubmit)="submit()">
          <div class="field">
            <label class="field__label" for="username">Username</label>
            <input
              id="username"
              class="input"
              type="text"
              formControlName="username"
              autocomplete="username"
              autocapitalize="none"
              spellcheck="false"
              aria-required="true"
              [attr.aria-invalid]="usernameError() ? true : null"
              [attr.aria-describedby]="usernameError() ? 'username-error' : null"
            />
            @if (usernameError(); as error) {
              <p id="username-error" class="field__error">{{ error }}</p>
            }
          </div>
          <div class="field">
            <label class="field__label" for="password">Password</label>
            <div class="password">
              <input
                #password
                id="password"
                class="input"
                [type]="shown() ? 'text' : 'password'"
                formControlName="password"
                autocomplete="current-password"
                autocapitalize="none"
                spellcheck="false"
                aria-required="true"
                [attr.aria-invalid]="passwordError() || refused() ? true : null"
                [attr.aria-describedby]="
                  passwordError() ? 'password-error' : refused() ? 'sign-in-message' : null
                "
              />
              <button
                type="button"
                class="button button--quiet password__toggle"
                aria-controls="password"
                (click)="shown.set(!shown())"
              >
                {{ shown() ? 'Hide' : 'Show' }}<span class="visually-hidden"> password</span>
              </button>
            </div>
            @if (passwordError(); as error) {
              <p id="password-error" class="field__error">{{ error }}</p>
            }
          </div>
          <button
            type="submit"
            class="button button--primary"
            [attr.aria-disabled]="busy() ? true : null"
          >
            {{ busy() ? 'Signing in...' : 'Sign in' }}
          </button>
          <!-- The message takes the place of the hint, so nothing moves when it arrives. -->
          <div class="sign-in__message">
            @if (problem()) {
              <p #message id="sign-in-message" class="sign-in__problem" role="alert" tabindex="-1">
                <app-icon name="bad" />
                <span>{{ problemText() }}</span>
              </p>
            } @else {
              <p class="field__hint">
                Accounts are made by the person who runs this server. Ask them if you need one.
              </p>
            }
          </div>
        </form>
        <section class="sign-in__about" aria-labelledby="about-title">
          <h2 id="about-title">No account?</h2>
          <p>
            Watch a recorded run instead. You see an AI agent investigate an incident in a simulated
            online shop, step by step, with the evidence it used. Then you decide whether its fix
            should run.
          </p>
          <a class="button button--secondary" routerLink="/replays">Watch a recorded run</a>
        </section>
      </div>
    </div>
  `,
})
export class SignInPage {
  protected readonly auth = inject(AuthService);
  private readonly connection = inject(ConnectionService);
  private readonly router = inject(Router);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly message = viewChild<ElementRef<HTMLElement>>('message');
  private readonly password = viewChild.required<ElementRef<HTMLInputElement>>('password');

  protected readonly form = new FormGroup({
    username: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.pattern(USERNAME)],
    }),
    password: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.maxLength(MAX_PASSWORD)],
    }),
  });

  protected readonly shown = signal(false);
  protected readonly busy = signal(false);
  protected readonly problem = signal<ApiProblem | null>(null);
  private readonly submitted = signal(false);
  /** The session check failed on the way here, though the server is reachable (an error, a limit). */
  private readonly unchecked = signal(!this.auth.signedOut());
  protected readonly unsure = computed(
    () => this.unchecked() && this.connection.server() === 'online',
  );
  /** Wrong username or password: said in one message, without telling which. */
  protected readonly refused = computed(() => this.problem()?.code === 'unauthenticated');
  protected readonly problemText = computed(() => {
    const problem = this.problem();
    if (!problem) return '';
    switch (problem.code) {
      case 'unauthenticated':
        return problem.message;
      case 'rate_limited':
        return `Too many attempts. Wait ${
          problem.retryAfterS ? plural(problem.retryAfterS, 'second') : 'a minute'
        }, then try again.`;
      default: {
        const { what, action } = describeProblem(problem);
        return `${what} ${action}`;
      }
    }
  });

  protected usernameError(): string | null {
    return errorText(this.form.controls.username, USERNAME_ERRORS, this.submitted());
  }

  protected passwordError(): string | null {
    return errorText(this.form.controls.password, PASSWORD_ERRORS, this.submitted());
  }

  protected async submit(): Promise<void> {
    if (this.busy()) return;
    this.submitted.set(true);
    this.problem.set(null);
    if (this.form.invalid) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    this.busy.set(true);
    this.shown.set(false);
    try {
      const { username, password } = this.form.getRawValue();
      await this.auth.signIn(username, password);
      await this.router.navigateByUrl(this.auth.takeReturnUrl());
    } catch (error) {
      this.fail(toProblem(error));
    } finally {
      this.busy.set(false);
    }
  }

  protected async recheck(): Promise<void> {
    try {
      const session = await this.auth.load();
      this.unchecked.set(false);
      if (session) await this.router.navigateByUrl(this.auth.takeReturnUrl());
    } catch {
      // Still no answer: the banner stays.
    }
  }

  private fail(problem: ApiProblem): void {
    this.problem.set(problem);
    applyServerErrors(problem, this.form.controls);
    if (this.form.invalid) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    afterNextRender(
      () => {
        if (!this.refused()) {
          this.message()?.nativeElement.focus();
          return;
        }
        const field = this.password().nativeElement;
        field.focus();
        field.select();
      },
      { injector: this.injector },
    );
  }
}
