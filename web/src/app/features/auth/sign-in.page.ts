import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { AuthService } from '../../core/auth.service';
import { Banner } from '../../shared/banner';

/** Placeholder: the dashboard agent builds the sign-in form here. */
@Component({
  selector: 'app-sign-in-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Banner],
  template: `
    <div class="page">
      <h1>Sign in</h1>
      @if (auth.notice(); as notice) {
        <app-banner tone="warn">{{ notice }}</app-banner>
      }
    </div>
  `,
})
export class SignInPage {
  protected readonly auth = inject(AuthService);
}
