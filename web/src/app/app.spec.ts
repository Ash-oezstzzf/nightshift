import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import {
  NavigationEnd,
  Router,
  TitleStrategy,
  provideRouter,
  withComponentInputBinding,
} from '@angular/router';
import { sessionFor } from '../testing/fixtures';
import { App } from './app';
import { routes } from './app.routes';
import { AuthService } from './core/auth.service';
import { ApiProblem } from './core/api-problem';
import type { ReadyStatus } from './core/api-types';
import { ConnectionService } from './core/connection.service';
import { ModeService } from './core/mode.service';
import { ShiftClockService } from './core/shift-clock.service';
import { PageTitleStrategy } from './core/title.strategy';

describe('App shell', () => {
  const server = signal<'unknown' | 'online' | 'offline'>('online');
  const ready = signal<ReadyStatus | null>(null);
  const modelMissing = signal(false);
  const notReady = signal(false);
  const connection = {
    server,
    ready,
    modelMissing,
    notReady,
    offline: () => server() === 'offline',
    checking: signal(false),
    start: vi.fn(),
    stop: vi.fn(),
    checkNow: vi.fn(),
  };
  let fixture: ComponentFixture<App>;
  let page: HTMLElement;
  let http: HttpTestingController;
  let router: Router;

  const find = <T extends Element>(selector: string): T => {
    const element = page.querySelector<T>(selector);
    if (!element) throw new Error(`no ${selector}`);
    return element;
  };
  const text = (selector: string): string =>
    find(selector).textContent?.replace(/\s+/g, ' ').trim() ?? '';
  const button = (label: string): HTMLButtonElement => {
    const found = [...page.querySelectorAll('button')].find((b) => b.textContent?.includes(label));
    if (!found) throw new Error(`no button ${label}`);
    return found;
  };

  beforeEach(() => {
    server.set('online');
    modelMissing.set(false);
    notReady.set(false);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter(routes, withComponentInputBinding()),
        { provide: TitleStrategy, useClass: PageTitleStrategy },
        { provide: ConnectionService, useValue: connection },
      ],
    });
    document.documentElement.setAttribute('data-theme', 'dark');
    http = TestBed.inject(HttpTestingController);
    router = TestBed.inject(Router);
    fixture = TestBed.createComponent(App);
    page = fixture.nativeElement as HTMLElement;
    document.body.append(page);
  });
  afterEach(() => {
    fixture.destroy();
    document.documentElement.removeAttribute('data-theme');
    Reflect.deleteProperty(document, 'fonts');
    localStorage.clear();
  });

  async function open(url: string): Promise<void> {
    await router.navigateByUrl(url);
    await fixture.whenStable();
  }
  async function signIn(temporary = false): Promise<void> {
    const answer = TestBed.inject(AuthService).signIn('ash', 'x');
    const session = { ...sessionFor('approver'), must_change_password: temporary };
    http.expectOne('/api/v1/auth/login').flush(session);
    await answer;
  }

  it.each([
    ['/replays', 'Recorded runs'],
    ['/nothing/here', 'Page not found'],
  ])('shows %s with its own heading and title', async (url, heading) => {
    await open(url);
    expect(text('h1')).toBe(heading);
    expect(document.title).toBe(`${heading} | Nightshift`);
    expect(page.querySelectorAll('h1')).toHaveLength(1);
  });

  it('draws a new page whole at once, so its message never pushes it down later', async () => {
    await signIn();
    await open('/replays');
    TestBed.inject(AuthService).expire();
    let first: string | null | undefined;
    const events = router.events.subscribe((event) => {
      if (event instanceof NavigationEnd) first = page.querySelector('.banner')?.textContent;
    });
    await open('/sign-in');
    events.unsubscribe();
    expect(first).toContain('Your session ended. Sign in again.');
  });

  it('fetches the font for evidence IDs before any text needs it', () => {
    const load = vi.fn().mockResolvedValue([]);
    Object.defineProperty(document, 'fonts', { configurable: true, value: { load } });
    TestBed.createComponent(App).destroy();
    expect(load).toHaveBeenCalledExactlyOnceWith('1rem "Atkinson Hyperlegible Mono Variable"');
  });

  it('shows who is signed in, the clock and the mode, and moves focus on navigation', async () => {
    await signIn();
    await open('/');
    TestBed.inject(ShiftClockService).set(95);
    await fixture.whenStable();
    expect(text('h1')).toBe('The shop');
    expect(text('.header__user')).toBe('Signed in as ash (approver)');
    expect(text('.clock')).toBe('Simulated time 09:35 tick 95');
    expect(text('.mode-switch [aria-current]')).toBe('Live');
    expect(connection.start).toHaveBeenCalled();

    await open('/replays');
    expect(text('.mode-switch [aria-current]')).toBe('Replay');
    expect(page.querySelector('.header__user')).toBeNull();
    expect(page.querySelector('.clock')).toBeNull();
    expect(document.activeElement?.id).toBe('main');
    expect(connection.stop).toHaveBeenCalled();
  });

  it('leads to the password page from the header, in Live mode only', async () => {
    await signIn();
    await open('/password');
    expect(document.title).toBe('Change password | Nightshift');
    const link = find<HTMLAnchorElement>('a.header__icon');
    expect(link.textContent?.trim()).toBe('Change password');
    expect(link.getAttribute('aria-current')).toBe('page');
    await open('/replays');
    expect(page.querySelector('a.header__icon')).toBeNull();
  });

  it('opens the password page instead of the shop with a temporary password', async () => {
    await signIn(true);
    modelMissing.set(true);
    await open('/');
    expect(router.url).toBe('/password');
    expect(document.title).toBe('Choose your own password | Nightshift');
    expect(page.querySelectorAll('.banner')).toHaveLength(1);
    expect(text('.banner')).toContain('Your password is temporary.');
    expect(button('Sign out')).toBeTruthy();
  });

  it('skips to the content without changing the address', async () => {
    await open('/replays');
    find<HTMLAnchorElement>('.skip-link').click();
    expect(document.activeElement?.id).toBe('main');
    expect(router.url).toBe('/replays');
  });

  it('opens the small-screen menu and closes it with Escape', async () => {
    await open('/replays');
    const menu = button('Menu');
    menu.click();
    await fixture.whenStable();
    expect(menu.getAttribute('aria-expanded')).toBe('true');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await fixture.whenStable();
    expect(menu.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(menu);
  });

  it('switches the theme', async () => {
    await open('/replays');
    button('Use the light theme').click();
    await fixture.whenStable();
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(button('Use the dark theme')).toBeTruthy();
  });

  it('shows one banner for the most serious problem, in Live mode only', async () => {
    await signIn();
    await open('/');
    modelMissing.set(true);
    await fixture.whenStable();
    expect(text('.banner')).toContain('ollama pull qwen3:4b');
    notReady.set(true);
    ready.set({ status: 'not_ready', checks: { audit_log: 'failed', model: 'missing' } });
    await fixture.whenStable();
    expect(text('.banner')).toContain('one of its checks failed: audit log.');
    server.set('offline');
    await fixture.whenStable();
    expect(page.querySelectorAll('.banner')).toHaveLength(1);
    expect(text('.banner')).toContain(`Can't reach the Nightshift server at ${location.origin}.`);
    button('Try again').click();
    expect(connection.checkNow).toHaveBeenCalled();
    await open('/replays');
    expect(page.querySelector('.banner')).toBeNull();
  });

  it('signs out, or says that it did not work', async () => {
    const auth = TestBed.inject(AuthService);
    await signIn();
    await open('/');
    const signOut = vi
      .spyOn(auth, 'signOut')
      .mockRejectedValueOnce(new ApiProblem({ status: 0, code: 'offline', message: '' }));
    button('Sign out').click();
    await vi.waitFor(() => expect(text('.banner')).toContain('You are still signed in'));
    signOut.mockRestore();
    button('Sign out').click();
    http.expectOne('/api/v1/auth/logout').flush(null);
    await vi.waitFor(() => expect(router.url).toBe('/sign-in'));
    await fixture.whenStable();
    expect(text('h1')).toBe('Sign in');
  });

  it('picks up the old session when the server comes back', async () => {
    server.set('offline');
    const navigation = router.navigateByUrl('/');
    for (let i = 0; i < 2; i++) {
      await vi.waitFor(() =>
        http.expectOne('/api/v1/auth/session').error(new ProgressEvent('error')),
      );
    }
    await navigation;
    expect(router.url).toBe('/sign-in');
    server.set('online');
    await vi.waitFor(() => http.expectOne('/api/v1/auth/session').flush(sessionFor('viewer')));
    await vi.waitFor(() => expect(router.url).toBe('/'));
    expect(TestBed.inject(ModeService).mode()).toBe('live');
  });
});
