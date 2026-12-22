import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { ModeService } from '../core/mode.service';
import { ThemeService } from '../core/theme.service';
import { Icon } from '../shared/icon';
import { ShiftClock } from './shift-clock';

/** Product name, shift clock, mode, theme and who is signed in. Below 768px the actions fold away. */
@Component({
  selector: 'app-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RouterLink, RouterLinkActive, ShiftClock],
  host: { '(keydown.escape)': 'closeMenu()' },
  template: `
    <header class="header">
      <div class="header__inner">
        <a class="header__brand" [routerLink]="homeUrl()">Nightshift</a>
        <app-shift-clock class="header__clock" />
        <button
          #menuButton
          type="button"
          class="button button--quiet header__menu-button"
          aria-controls="header-actions"
          [attr.aria-expanded]="menuOpen()"
          (click)="menuOpen.set(!menuOpen())"
        >
          <app-icon [name]="menuOpen() ? 'close' : 'menu'" />
          Menu
        </button>
        <div id="header-actions" class="header__actions" [class.header__actions--open]="menuOpen()">
          <nav class="mode-switch" aria-label="Mode">
            @if (!mode.replayOnly) {
              <a
                class="mode-switch__option"
                routerLink="/"
                [attr.aria-current]="mode.isReplay() ? null : 'true'"
                >Live</a
              >
            }
            <a
              class="mode-switch__option"
              routerLink="/replays"
              [attr.aria-current]="mode.isReplay() ? 'true' : null"
              >Replay</a
            >
          </nav>
          @if (user(); as person) {
            <p class="header__user">
              <span class="visually-hidden">Signed in as </span>{{ person.username }} ({{
                person.role
              }})
            </p>
          }
          @if (user()) {
            <a
              class="button button--quiet header__icon"
              title="Change password"
              routerLink="/password"
              routerLinkActive
              ariaCurrentWhenActive="page"
            >
              <app-icon name="key" />
              <span class="header__icon-label">Change password</span>
            </a>
          }
          <button
            type="button"
            class="button button--quiet header__icon"
            [title]="themeLabel()"
            (click)="theme.toggle()"
          >
            <app-icon [name]="theme.theme() === 'dark' ? 'sun' : 'moon'" />
            <span class="header__icon-label">{{ themeLabel() }}</span>
          </button>
          @if (user()) {
            <button type="button" class="button button--secondary" (click)="signOut.emit()">
              Sign out
            </button>
          }
        </div>
      </div>
    </header>
  `,
})
export class Header {
  readonly signOut = output();

  protected readonly mode = inject(ModeService);
  protected readonly theme = inject(ThemeService);
  private readonly auth = inject(AuthService);
  private readonly menuButton = viewChild.required<ElementRef<HTMLButtonElement>>('menuButton');

  protected readonly menuOpen = signal(false);
  /** A session has no meaning in Replay, so it is not shown there. */
  protected readonly user = computed(() => (this.mode.isReplay() ? null : this.auth.user()));
  protected readonly homeUrl = computed(() => (this.mode.isReplay() ? '/replays' : '/'));
  protected readonly themeLabel = computed(() =>
    this.theme.theme() === 'dark' ? 'Use the light theme' : 'Use the dark theme',
  );

  constructor() {
    inject(Router)
      .events.pipe(
        filter((event) => event instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.menuOpen.set(false));
  }

  protected closeMenu(): void {
    if (!this.menuOpen()) return;
    this.menuOpen.set(false);
    this.menuButton().nativeElement.focus();
  }
}
