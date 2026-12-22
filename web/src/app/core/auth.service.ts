import { Injectable, computed, inject, signal } from '@angular/core';
import { ApiClient, toProblem } from './api-client';
import type { Role, SessionInfo } from './api-types';

const RANK: Readonly<Record<Role, number>> = { viewer: 0, operator: 1, approver: 2 };

export const SESSION_ENDED = 'Your session ended. Sign in again.';
/** The page that changes the password. */
export const PASSWORD_URL = '/password';

/**
 * Who is signed in. The session itself is an HttpOnly cookie the page can't read; the CSRF token is
 * kept in memory only. Role checks here only shape the UI: the server decides.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly api = inject(ApiClient);
  private readonly current = signal<SessionInfo | null>(null);
  private readonly noticeText = signal<string | null>(null);
  private knownSignedOut = false;
  private returnUrl: string | null = null;
  private loading: Promise<SessionInfo | null> | null = null;

  readonly session = this.current.asReadonly();
  readonly user = computed(() => this.current()?.user ?? null);
  readonly role = computed(() => this.current()?.user.role ?? null);
  /** Signed in with a temporary password: Live pages wait until the person has chosen their own. */
  readonly mustChangePassword = computed(() => this.current()?.must_change_password ?? false);
  /** A message for the sign-in page, for example that the session ended. */
  readonly notice = this.noticeText.asReadonly();

  /** True once the server has said that nobody is signed in, so there is no need to ask again. */
  signedOut(): boolean {
    return this.knownSignedOut;
  }

  csrfToken(): string | null {
    return this.current()?.csrf_token ?? null;
  }

  /** True when the signed-in role is `needed` or a higher one. */
  can(needed: Role): boolean {
    const role = this.role();
    return role !== null && RANK[role] >= RANK[needed];
  }

  /**
   * Picks up the session of an existing cookie. Resolves to null when there is none; rejects with an
   * ApiProblem when the server can't tell (offline, for example).
   */
  load(): Promise<SessionInfo | null> {
    const session = this.current();
    if (session) return Promise.resolve(session);
    this.loading ??= this.fetchSession().finally(() => (this.loading = null));
    return this.loading;
  }

  async signIn(username: string, password: string): Promise<SessionInfo> {
    const session = await this.api.login({ username, password });
    this.noticeText.set(null);
    this.start(session);
    return session;
  }

  /** Replaces the password. The server ends every session and answers with a new one for this browser. */
  async changePassword(currentPassword: string, newPassword: string): Promise<void> {
    this.start(
      await this.api.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    );
  }

  /** Called when the server answers that the password is temporary. */
  requirePasswordChange(returnUrl: string): void {
    this.current.update((session) => session && { ...session, must_change_password: true });
    this.keepReturnUrl(returnUrl);
  }

  /**
   * Ends the session on the server first. If that fails, the person is still signed in and is told so,
   * except when the session was already gone.
   */
  async signOut(): Promise<void> {
    try {
      await this.api.logout();
    } catch (error) {
      if (toProblem(error).code !== 'unauthenticated') throw error;
    }
    this.current.set(null);
    this.knownSignedOut = true;
    this.noticeText.set(null);
    this.returnUrl = null;
  }

  /** Called when the server answers 401: forget the session and say why the sign-in page is back. */
  expire(returnUrl: string | null = null): void {
    this.current.set(null);
    this.knownSignedOut = true;
    this.noticeText.set(SESSION_ENDED);
    if (returnUrl !== PASSWORD_URL) this.returnUrl = returnUrl;
  }

  /** Remembers where to go after signing in. In memory, so a link can never set it. */
  rememberReturnUrl(url: string): void {
    this.returnUrl = url;
  }

  /** The page to open after choosing a password. Looking around meanwhile does not change it. */
  keepReturnUrl(url: string): void {
    if (url !== PASSWORD_URL) this.returnUrl ??= url;
  }

  /** The page to open after signing in or choosing a password (once), or the dashboard. */
  takeReturnUrl(): string {
    const url = this.returnUrl ?? '/';
    this.returnUrl = null;
    return url.startsWith('/sign-in') ? '/' : url;
  }

  private start(session: SessionInfo): void {
    this.current.set(session);
    this.knownSignedOut = false;
  }

  private async fetchSession(): Promise<SessionInfo | null> {
    const session = await this.api.session();
    if (session) this.start(session);
    else this.knownSignedOut = true;
    return session;
  }
}
