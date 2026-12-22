import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { sessionFor } from '../../../testing/fixtures';
import { ApiClient } from '../../core/api-client';
import { ApiProblem, type ApiProblemInit } from '../../core/api-problem';
import { AuthService } from '../../core/auth.service';
import { ConnectionService } from '../../core/connection.service';
import { SignInPage } from './sign-in.page';

const problem = (init: Partial<ApiProblemInit>): ApiProblem =>
  new ApiProblem({ status: 401, code: 'unauthenticated', message: 'Sign-in failed.', ...init });

describe('SignInPage', () => {
  const api = { login: vi.fn(), session: vi.fn() };
  const server = signal<'online' | 'offline'>('online');
  let fixture: ComponentFixture<SignInPage>;
  let page: HTMLElement;
  let auth: AuthService;

  beforeEach(async () => {
    api.login.mockReset();
    api.session.mockReset().mockResolvedValue(null);
    server.set('online');
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiClient, useValue: api },
        { provide: ConnectionService, useValue: { server } },
      ],
    });
    auth = TestBed.inject(AuthService);
    await auth.load();
  });
  afterEach(() => fixture.destroy());

  async function open(): Promise<void> {
    fixture = TestBed.createComponent(SignInPage);
    page = fixture.nativeElement as HTMLElement;
    document.body.append(page);
    await fixture.whenStable();
  }
  const text = (selector: string): string =>
    page.querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
  const input = (id: string): HTMLInputElement => {
    const element = page.querySelector<HTMLInputElement>(`#${id}`);
    if (!element) throw new Error(`no ${id}`);
    return element;
  };
  async function fill(id: string, value: string): Promise<void> {
    input(id).value = value;
    input(id).dispatchEvent(new Event('input'));
    await fixture.whenStable();
  }
  async function submit(): Promise<void> {
    page.querySelector<HTMLButtonElement>('button[type="submit"]')?.click();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  it('has labelled fields that password managers know', async () => {
    await open();
    expect(text('h1')).toBe('Sign in');
    expect(text('label[for="username"]')).toBe('Username');
    expect(input('username').autocomplete).toBe('username');
    expect(input('password').autocomplete).toBe('current-password');
    expect(page.querySelector('a[href="/replays"]')?.textContent).toContain('Watch a recorded run');
    expect(page.querySelector('app-banner')).toBeNull();
  });

  it('checks the limits before asking the server', async () => {
    await open();
    await submit();
    expect(text('#username-error')).toBe('Enter your username.');
    expect(text('#password-error')).toBe('Enter your password.');
    expect(document.activeElement?.id).toBe('username');
    expect(input('username').getAttribute('aria-describedby')).toBe('username-error');
    await fill('username', 'Ash B');
    expect(text('#username-error')).toContain('lower-case letters');
    await fill('username', 'ash');
    await fill('password', 'x'.repeat(129));
    expect(page.querySelector('#username-error')).toBeNull();
    expect(text('#password-error')).toBe('Passwords have at most 128 characters.');
    expect(api.login).not.toHaveBeenCalled();
  });

  it('shows and hides the password', async () => {
    await open();
    const toggle = page.querySelector<HTMLButtonElement>('.password__toggle');
    expect(toggle?.textContent?.trim()).toBe('Show password');
    toggle?.click();
    await fixture.whenStable();
    expect(input('password').type).toBe('text');
    expect(toggle?.textContent?.trim()).toBe('Hide password');
  });

  it('signs in and goes back to the page the person wanted', async () => {
    auth.rememberReturnUrl('/incidents/inc-a10000000001');
    const go = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    let answer: (value: unknown) => void = () => undefined;
    api.login.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await open();
    await fill('username', 'ash');
    await fill('password', ' keep my spaces ');
    await submit();
    expect(text('button[type="submit"]')).toBe('Signing in...');
    await submit();
    expect(api.login).toHaveBeenCalledTimes(1);
    expect(api.login).toHaveBeenCalledWith({ username: 'ash', password: ' keep my spaces ' });
    answer(sessionFor('approver'));
    await new Promise((resolve) => setTimeout(resolve));
    expect(go).toHaveBeenCalledWith('/incidents/inc-a10000000001');
  });

  it.each<[string, Partial<ApiProblemInit>, string, string]>([
    ['a wrong password', {}, 'Sign-in failed.', 'password'],
    [
      'too many attempts',
      { status: 429, code: 'rate_limited', retryAfterS: 30 },
      'Too many attempts. Wait 30 seconds, then try again.',
      'sign-in-message',
    ],
    [
      'too many attempts without a time',
      { status: 429, code: 'rate_limited' },
      'Too many attempts. Wait a minute, then try again.',
      'sign-in-message',
    ],
    [
      'no server',
      { status: 0, code: 'offline' },
      "Can't reach the Nightshift server. Check that it is running, then try again.",
      'sign-in-message',
    ],
  ])('explains %s and moves focus there', async (_why, init, message, focus) => {
    api.login.mockRejectedValue(problem(init));
    await open();
    await fill('username', 'ash');
    await fill('password', 'nope');
    await submit();
    expect(text('[role="alert"]')).toBe(message);
    expect(document.activeElement?.id).toBe(focus);
    expect(input('password').value).toBe('nope');
    expect(text('button[type="submit"]')).toBe('Sign in');
  });

  it("puts the server's field errors on the fields", async () => {
    api.login.mockRejectedValue(
      problem({ status: 422, code: 'validation_error', fields: { username: 'Not valid.' } }),
    );
    await open();
    await fill('username', 'ash');
    await fill('password', 'nope');
    await submit();
    expect(text('#username-error')).toBe('Not valid.');
    expect(document.activeElement?.id).toBe('username');
  });

  it('says that the session ended', async () => {
    auth.expire('/');
    await open();
    expect(text('app-banner')).toBe('Your session ended. Sign in again.');
  });

  it('says when the session check failed, and checks again', async () => {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiClient, useValue: api },
        { provide: ConnectionService, useValue: { server } },
      ],
    });
    const go = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    await open();
    expect(text('app-banner')).toContain("couldn't say whether you are already signed in");
    const again = page.querySelector<HTMLButtonElement>('app-banner button');
    api.session.mockRejectedValueOnce(problem({ status: 500, code: 'internal' }));
    again?.click();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect(page.querySelector('app-banner')).not.toBeNull();
    api.session.mockResolvedValueOnce(sessionFor('viewer'));
    again?.click();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect(go).toHaveBeenCalledWith('/');
    expect(page.querySelector('app-banner')).toBeNull();
  });
});
