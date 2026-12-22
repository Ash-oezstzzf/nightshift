import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { sessionFor } from '../../../testing/fixtures';
import { AnnouncerService } from '../../core/announcer.service';
import { ApiClient } from '../../core/api-client';
import { ApiProblem, type ApiProblemInit } from '../../core/api-problem';
import { AuthService } from '../../core/auth.service';
import { PasswordPage } from './password.page';

const OLD = 'the old password';
const NEW = 'quiet-harbour-lantern';
const DONE = 'Password changed. Your other sessions have ended.';

const problem = (init: Partial<ApiProblemInit>): ApiProblem =>
  new ApiProblem({ status: 422, code: 'validation_error', message: 'Not valid.', ...init });

describe('PasswordPage', () => {
  const api = { login: vi.fn(), changePassword: vi.fn() };
  let fixture: ComponentFixture<PasswordPage>;
  let page: HTMLElement;
  let auth: AuthService;

  beforeEach(() => {
    api.login.mockReset();
    api.changePassword.mockReset();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ApiClient, useValue: api }],
    });
    auth = TestBed.inject(AuthService);
  });
  afterEach(() => fixture.destroy());

  async function open(temporary = false): Promise<void> {
    api.login.mockResolvedValue({ ...sessionFor('viewer'), must_change_password: temporary });
    await auth.signIn('vera', OLD);
    fixture = TestBed.createComponent(PasswordPage);
    page = fixture.nativeElement as HTMLElement;
    document.body.append(page);
    await fixture.whenStable();
  }
  const text = (selector: string): string =>
    page.querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
  const input = (id: string): HTMLInputElement => {
    const element = page.querySelector<HTMLInputElement>(`input#${id}`);
    if (!element) throw new Error(`no ${id}`);
    return element;
  };
  async function fill(current: string, next: string, again = next): Promise<void> {
    for (const [id, value] of Object.entries({
      current_password: current,
      new_password: next,
      again,
    })) {
      input(id).value = value;
      input(id).dispatchEvent(new Event('input'));
    }
    await fixture.whenStable();
  }
  async function submit(): Promise<void> {
    page.querySelector<HTMLButtonElement>('button[type="submit"]')?.click();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  it('has labelled fields that password managers know, and says the rules first', async () => {
    await open();
    expect(text('h1')).toBe('Change password');
    expect(page.querySelector('app-banner')).toBeNull();
    expect(text('label[for="current_password"]')).toBe('Current password');
    expect(text('label[for="new_password"]')).toBe('New password');
    expect(text('label[for="again"]')).toBe('New password again');
    expect(
      ['current_password', 'new_password', 'again'].map((id) =>
        input(id).getAttribute('autocomplete'),
      ),
    ).toEqual(['current-password', 'new-password', 'new-password']);
    expect(page.querySelector<HTMLInputElement>('[autocomplete="username"]')?.value).toBe('vera');
    expect(input('new_password').getAttribute('aria-describedby')).toBe('new_password-hint');
    expect(text('#new_password-hint')).toContain('Use 12 to 128 characters.');
  });

  it('checks every field before asking the server', async () => {
    await open();
    await submit();
    expect(text('#current_password-error')).toBe('Enter your current password.');
    expect(text('#new_password-error')).toBe('Enter a new password.');
    expect(text('#again-error')).toBe('Enter the new password again.');
    expect(document.activeElement?.id).toBe('current_password');

    await fill(OLD, 'elevenchars', 'something');
    await submit();
    expect(page.querySelector('#current_password-error')).toBeNull();
    expect(text('#new_password-error')).toBe('Use at least 12 characters.');
    expect(input('new_password').getAttribute('aria-describedby')).toBe(
      'new_password-error new_password-hint',
    );
    expect(text('#again-error')).toBe('This does not match the new password.');
    expect(document.activeElement?.id).toBe('new_password');

    await fill(OLD, OLD);
    expect(text('#new_password-error')).toBe(
      'Choose a password that differs from the current one.',
    );
    await fill(OLD, 'x'.repeat(129));
    expect(text('#new_password-error')).toBe('Passwords have at most 128 characters.');
    // Eleven characters, though twice as many code units.
    await fill(OLD, '\u{1F511}'.repeat(11));
    expect(text('#new_password-error')).toBe('Use at least 12 characters.');
    expect(api.changePassword).not.toHaveBeenCalled();
  });

  it('compares the two new passwords again when the first one changes', async () => {
    await open();
    await fill(OLD, NEW, 'quiet-harbour-lamp');
    await submit();
    expect(text('#again-error')).toBe('This does not match the new password.');
    await fill(OLD, 'quiet-harbour-lamp');
    expect(page.querySelector('#again-error')).toBeNull();
  });

  it('shows one password at a time', async () => {
    await open();
    const toggles = [...page.querySelectorAll<HTMLButtonElement>('.password__toggle')];
    const names = (): string[] => toggles.map((t) => t.textContent?.trim() ?? '');
    expect(names()).toEqual([
      'Show current password',
      'Show new password',
      'Show new password again',
    ]);
    toggles[1]?.click();
    await fixture.whenStable();
    expect(input('new_password').type).toBe('text');
    expect(names()[1]).toBe('Hide new password');
    toggles[2]?.click();
    await fixture.whenStable();
    expect(input('new_password').type).toBe('password');
    expect(input('again').type).toBe('text');
  });

  it('changes the password once, says so and empties the form', async () => {
    const announce = vi.spyOn(TestBed.inject(AnnouncerService), 'announce');
    let answer: (value: unknown) => void = () => undefined;
    api.changePassword.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await open();
    await fill(` ${OLD} `, NEW);
    await submit();
    expect(text('button[type="submit"]')).toBe('Changing password...');
    await submit();
    expect(api.changePassword).toHaveBeenCalledExactlyOnceWith({
      current_password: ` ${OLD} `,
      new_password: NEW,
    });
    answer({ ...sessionFor('viewer'), csrf_token: 'fresh' });
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect(text('.sign-in__done')).toBe(DONE);
    expect(announce).toHaveBeenCalledWith(DONE);
    expect(input('new_password').value).toBe('');
    expect(page.querySelector('.field__error')).toBeNull();
    expect(auth.csrfToken()).toBe('fresh');
  });

  it('says why a temporary password comes first, then goes on to the wanted page', async () => {
    const go = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    auth.keepReturnUrl('/incidents/inc-a10000000001');
    api.changePassword.mockResolvedValue(sessionFor('viewer'));
    await open(true);
    expect(text('h1')).toBe('Choose your own password');
    expect(text('app-banner')).toBe(
      'Your password is temporary. Choose your own, then you can go on.',
    );
    expect(page.querySelector('a[href="/replays"]')).not.toBeNull();
    expect(page.querySelector('a[href="/"]')).toBeNull();
    await fill(OLD, NEW);
    await submit();
    expect(go).toHaveBeenCalledExactlyOnceWith('/incidents/inc-a10000000001');
    expect(text('h1')).toBe('Choose your own password');
  });

  it.each([
    ['current_password', 'This is not your current password.'],
    ['new_password', 'This password is a common word or number and too easy to guess.'],
  ])("puts the server's words about %s on the field", async (field, message) => {
    api.changePassword.mockRejectedValue(problem({ fields: { [field]: message } }));
    await open();
    await fill(OLD, NEW);
    await submit();
    expect(text(`#${field}-error`)).toBe(message);
    expect(document.activeElement?.id).toBe(field);
    expect(page.querySelector('[role="alert"]')).toBeNull();
    expect(input('new_password').value).toBe(NEW);
  });

  it.each<[string, Partial<ApiProblemInit>, string]>([
    [
      'too many attempts',
      { status: 429, code: 'rate_limited', retryAfterS: 287 },
      'Too many attempts. Wait 5 minutes, then try again.',
    ],
    [
      'a password that could not be saved',
      { status: 503, code: 'internal', message: 'The password could not be changed right now.' },
      'The password could not be changed right now.',
    ],
    [
      'no server',
      { status: 0, code: 'offline' },
      "Can't reach the Nightshift server. Check that it is running, then try again.",
    ],
  ])('explains %s and moves focus there', async (_why, init, message) => {
    api.changePassword.mockRejectedValue(problem(init));
    await open();
    await fill(OLD, NEW);
    await submit();
    expect(text('[role="alert"]')).toBe(message);
    expect(document.activeElement).toBe(page.querySelector('[role="alert"]'));
  });

  it('leaves an ended session to the sign-in page', async () => {
    api.changePassword.mockRejectedValue(problem({ status: 401, code: 'unauthenticated' }));
    await open();
    await fill(OLD, NEW);
    await submit();
    expect(page.querySelector('[role="alert"]')).toBeNull();
  });
});
