import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { NavigationEnd, Router, RouterOutlet } from '@angular/router';
import { filter } from 'rxjs';
import { AnnouncerService } from './core/announcer.service';
import { AuthService } from './core/auth.service';
import { ConnectionService } from './core/connection.service';
import { ModeService } from './core/mode.service';
import { ShiftClockService } from './core/shift-clock.service';
import { Header } from './shell/header';
import { StatusBanners } from './shell/status-banners';

const pathOf = (url: string): string => url.split(/[?#]/, 1)[0] ?? '';

/** The shell: skip link, header, banners, the current page and the live region. */
@Component({
  selector: 'app-root',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Header, RouterOutlet, StatusBanners],
  template: `
    <a class="skip-link" href="#main" (click)="skipToMain($event)">Skip to the main content</a>
    <app-header (signOut)="signOut()" />
    <main id="main" class="main" tabindex="-1" #main>
      <app-status-banners [signOutFailed]="signOutFailed()" (signOut)="signOut()" />
      <router-outlet />
    </main>
    <p class="visually-hidden" aria-live="polite" aria-atomic="true">{{ announcer.message() }}</p>
  `,
})
export class App {
  protected readonly announcer = inject(AnnouncerService);
  private readonly auth = inject(AuthService);
  private readonly clock = inject(ShiftClockService);
  private readonly connection = inject(ConnectionService);
  private readonly mode = inject(ModeService);
  private readonly router = inject(Router);
  private readonly title = inject(Title);
  private readonly main = viewChild.required<ElementRef<HTMLElement>>('main');

  protected readonly signOutFailed = signal(false);
  private readonly path = signal<string | null>(null);
  private readonly backOnline = computed(() => this.connection.server() === 'online');

  constructor() {
    this.router.events
      .pipe(
        filter((event) => event instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe((event) => this.onNavigated(pathOf(event.urlAfterRedirects)));

    // Replay needs no server, so it never asks for one.
    effect(() => {
      if (this.mode.isReplay()) this.connection.stop();
      else this.connection.start();
    });

    // The server is back while the sign-in page waits: a cookie from before may still be good.
    effect(() => {
      if (this.backOnline()) untracked(() => void this.resumeSession());
    });
  }

  protected skipToMain(event: Event): void {
    event.preventDefault(); // "#main" would resolve against <base href>, not this page
    this.main().nativeElement.focus();
  }

  protected async signOut(): Promise<void> {
    this.signOutFailed.set(false);
    try {
      await this.auth.signOut();
      await this.router.navigateByUrl('/sign-in');
      this.announcer.announce('Signed out.');
    } catch {
      this.signOutFailed.set(true);
    }
  }

  private onNavigated(path: string): void {
    const previous = this.path();
    this.path.set(path);
    if (path === '/sign-in' || path === '/replays') this.clock.clear();
    // On the first load the browser announces the page itself.
    if (previous === null || previous === path) return;
    this.main().nativeElement.focus({ preventScroll: true });
    this.announcer.announce(this.title.getTitle());
  }

  private async resumeSession(): Promise<void> {
    if (this.path() !== '/sign-in' || this.auth.signedOut() || this.auth.session()) return;
    const session = await this.auth.load().catch(() => null);
    if (session && this.path() === '/sign-in') {
      await this.router.navigateByUrl(this.auth.takeReturnUrl());
    }
  }
}
