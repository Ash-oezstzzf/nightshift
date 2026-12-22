import {
  ChangeDetectionStrategy,
  Component,
  DOCUMENT,
  computed,
  inject,
  input,
  output,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { AuthService } from '../core/auth.service';
import { ConnectionService } from '../core/connection.service';
import { ModeService } from '../core/mode.service';
import { Banner } from '../shared/banner';

/** The banner slot: problems that concern the whole Live app. Only the most serious one shows. */
@Component({
  selector: 'app-status-banners',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Banner, RouterLink],
  template: `
    @if (signOutFailed()) {
      <app-banner tone="bad" role="alert">
        You are still signed in, because the server didn't answer. Try again.
        <button
          bannerAction
          type="button"
          class="button button--secondary"
          (click)="signOut.emit()"
        >
          Sign out
        </button>
      </app-banner>
    }
    @switch (state()) {
      @case ('offline') {
        <app-banner tone="bad" role="alert">
          Can't reach the Nightshift server at {{ origin }}.
          <button bannerAction type="button" class="button button--secondary" (click)="retry()">
            {{ retryLabel() }}
          </button>
          <a bannerAction class="button button--quiet" routerLink="/replays">
            Watch a recorded run
          </a>
        </app-banner>
      }
      @case ('not-ready') {
        <app-banner tone="bad" role="alert">
          The server is running, but one of its checks failed: {{ failedChecks() }}. Check the
          server log, then try again.
          <button bannerAction type="button" class="button button--secondary" (click)="retry()">
            {{ retryLabel() }}
          </button>
        </app-banner>
      }
      @case ('model-missing') {
        <app-banner tone="warn">
          The model isn't available. Start Ollama and run <code>ollama pull qwen3:4b</code>, then
          try again.
          <button bannerAction type="button" class="button button--secondary" (click)="retry()">
            {{ retryLabel() }}
          </button>
        </app-banner>
      }
    }
  `,
})
export class StatusBanners {
  readonly signOutFailed = input(false);
  readonly signOut = output();

  private readonly connection = inject(ConnectionService);
  private readonly auth = inject(AuthService);
  private readonly mode = inject(ModeService);
  protected readonly origin = inject(DOCUMENT).location.origin;

  protected readonly state = computed(() => {
    if (this.mode.isReplay()) return null;
    if (this.connection.offline()) return 'offline';
    if (this.connection.notReady()) return 'not-ready';
    // Not before a temporary password is replaced: until then nobody can investigate anyway.
    const signedIn = this.auth.session() !== null && !this.auth.mustChangePassword();
    return this.connection.modelMissing() && signedIn ? 'model-missing' : null;
  });
  protected readonly retryLabel = computed(() =>
    this.connection.checking() ? 'Checking...' : 'Try again',
  );
  protected readonly failedChecks = computed(() =>
    Object.entries(this.connection.ready()?.checks ?? {})
      .filter(([name, result]) => name !== 'model' && result !== 'ok')
      .map(([name]) => name.replaceAll('_', ' '))
      .join(', '),
  );

  protected retry(): void {
    void this.connection.checkNow();
  }
}
