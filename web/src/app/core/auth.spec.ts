import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ChangeDetectionStrategy, Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { errorEnvelope, sessionFor } from '../../testing/fixtures';
import { ApiClient } from './api-client';
import { AuthService, SESSION_ENDED } from './auth.service';
import { liveGuard, passwordGuard, signInGuard } from './guards';
import { ConnectionService } from './connection.service';
import { csrfInterceptor, offlineInterceptor, sessionInterceptor } from './interceptors';
import { ModeService, REPLAY_ONLY } from './mode.service';

@Component({ selector: 'app-stub', changeDetection: ChangeDetectionStrategy.OnPush, template: '' })
class Stub {}

const UNAUTHENTICATED = [
  errorEnvelope('unauthenticated'),
  { status: 401, statusText: 'Unauthorized' },
] as const;

/** Lets the promises between a request and its effects settle. */
const settle = (): Promise<void> => new Promise((done) => setTimeout(done));

function setup(replayOnly = false) {
  TestBed.configureTestingModule({
    providers: [
      provideHttpClient(
        withInterceptors([csrfInterceptor, sessionInterceptor, offlineInterceptor]),
      ),
      provideHttpClientTesting(),
      { provide: REPLAY_ONLY, useValue: replayOnly },
      provideRouter([
        { path: '', pathMatch: 'full', component: Stub, canActivate: [liveGuard] },
        { path: 'incidents/:id', component: Stub, canActivate: [liveGuard] },
        { path: 'sign-in', component: Stub, canActivate: [signInGuard] },
        { path: 'password', component: Stub, canActivate: [passwordGuard] },
        { path: 'replays', component: Stub },
        { path: 'replays/:id', component: Stub },
      ]),
    ],
  });
  return {
    auth: TestBed.inject(AuthService),
    http: TestBed.inject(HttpTestingController),
    router: TestBed.inject(Router),
  };
}

async function signedIn(
  auth: AuthService,
  http: HttpTestingController,
  temporary = false,
): Promise<void> {
  const answer = auth.signIn('ash', 'a password');
  const session = { ...sessionFor('approver'), must_change_password: temporary };
  http.expectOne('/api/v1/auth/login').flush(session);
  await answer;
}

describe('AuthService', () => {
  it('orders the roles: each includes the ones before it', async () => {
    const { auth, http } = setup();
    expect(auth.can('viewer')).toBe(false);
    const answer = auth.signIn('omar', 'a password');
    http.expectOne('/api/v1/auth/login').flush(sessionFor('operator'));
    await answer;
    expect([auth.can('viewer'), auth.can('operator'), auth.can('approver')]).toEqual([
      true,
      true,
      false,
    ]);
    expect(auth.user()?.username).toBe('omar');
  });

  it('asks for the session once, however many callers wait', async () => {
    const { auth, http } = setup();
    const both = Promise.all([auth.load(), auth.load()]);
    http.expectOne('/api/v1/auth/session').flush(sessionFor('viewer'));
    expect((await both).map((s) => s?.user.role)).toEqual(['viewer', 'viewer']);
    await auth.load();
    http.verify();
  });

  it('resolves to null without a session and rejects when the server is away', async () => {
    const { auth, http } = setup();
    const none = auth.load();
    http.expectOne('/api/v1/auth/session').flush(null);
    expect(await none).toBeNull();
    expect(auth.notice()).toBeNull();

    const away = auth.load();
    http.expectOne('/api/v1/auth/session').error(new ProgressEvent('error'));
    await expect(away).rejects.toMatchObject({ code: 'offline' });
  });

  it('forgets the session after signing out, and keeps it when the server did not answer', async () => {
    const { auth, http } = setup();
    await signedIn(auth, http);
    const failed = auth.signOut();
    http.expectOne('/api/v1/auth/logout').error(new ProgressEvent('error'));
    await expect(failed).rejects.toMatchObject({ code: 'offline' });
    expect(auth.session()).not.toBeNull();

    const done = auth.signOut();
    http.expectOne('/api/v1/auth/logout').flush(null, { status: 204, statusText: 'No Content' });
    await done;
    expect(auth.session()).toBeNull();
    expect(auth.csrfToken()).toBeNull();
  });

  it('replaces the session and its token after a new password', async () => {
    const { auth, http } = setup();
    await signedIn(auth, http, true);
    expect(auth.mustChangePassword()).toBe(true);
    const done = auth.changePassword('old one', 'new one');
    const call = http.expectOne('/api/v1/auth/password');
    const { request } = call;
    expect(request.body).toEqual({ current_password: 'old one', new_password: 'new one' });
    expect(request.headers.get('X-CSRF-Token')).toBe('test-csrf-token-approver');
    call.flush({ ...sessionFor('approver'), csrf_token: 'a-new-token' });
    await done;
    expect(auth.csrfToken()).toBe('a-new-token');
    expect(auth.mustChangePassword()).toBe(false);
  });

  it('gives the return address once and never the sign-in page', () => {
    const { auth } = setup();
    auth.rememberReturnUrl('/incidents/inc-1');
    expect(auth.takeReturnUrl()).toBe('/incidents/inc-1');
    expect(auth.takeReturnUrl()).toBe('/');
    auth.expire('/sign-in');
    expect(auth.takeReturnUrl()).toBe('/');
  });
});

describe('interceptors', () => {
  it('sends the CSRF token with every POST to the API and with nothing else', async () => {
    const { auth, http } = setup();
    await signedIn(auth, http);
    const api = TestBed.inject(ApiClient);
    void api.advance(1);
    void api.state();
    TestBed.inject(HttpClient).post('https://example.test/x', {}).subscribe();

    const token = (url: string) => http.expectOne(url).request.headers.get('X-CSRF-Token');
    expect(token('/api/v1/sim/advance')).toBe('test-csrf-token-approver');
    expect(token('/api/v1/state')).toBeNull();
    expect(token('https://example.test/x')).toBeNull();
  });

  it('reports a call that did not reach the server, but not the connection checks', async () => {
    const { http } = setup();
    const report = vi.spyOn(TestBed.inject(ConnectionService), 'reportFailure');
    const api = TestBed.inject(ApiClient);
    const calls = Promise.allSettled([api.health(), api.state(), api.incidents()]);
    http.expectOne('/api/v1/health').error(new ProgressEvent('error'));
    http.expectOne('/api/v1/incidents').flush(errorEnvelope('busy'), {
      status: 409,
      statusText: 'Conflict',
    });
    expect(report).not.toHaveBeenCalled();
    http.expectOne('/api/v1/state').error(new ProgressEvent('error'));
    await calls;
    expect(report).toHaveBeenCalledOnce();
  });

  it('sends no token before there is a session', () => {
    const { auth, http } = setup();
    void auth.signIn('ash', 'x').catch(() => null);
    expect(http.expectOne('/api/v1/auth/login').request.headers.has('X-CSRF-Token')).toBe(false);
  });

  it('goes to the sign-in page with a message on any 401', async () => {
    const { auth, http, router } = setup();
    await signedIn(auth, http);
    await router.navigateByUrl('/incidents/inc-1');
    const api = TestBed.inject(ApiClient);
    const calls = Promise.allSettled([api.state(), api.incidents()]);
    http.expectOne('/api/v1/state').flush(...UNAUTHENTICATED);
    http.expectOne('/api/v1/incidents').flush(...UNAUTHENTICATED);
    await calls;
    await settle();
    expect(router.url).toBe('/sign-in');
    expect(auth.notice()).toBe(SESSION_ENDED);
    expect(auth.takeReturnUrl()).toBe('/incidents/inc-1');
  });

  it('goes to the password page once when the server says the password is temporary', async () => {
    const { auth, http, router } = setup();
    await signedIn(auth, http);
    await router.navigateByUrl('/incidents/inc-1');
    const go = vi.spyOn(router, 'navigateByUrl');
    const api = TestBed.inject(ApiClient);
    const calls = Promise.allSettled([api.state(), api.incidents()]);
    const refusal = [
      errorEnvelope('password_change_required'),
      { status: 403, statusText: 'Forbidden' },
    ] as const;
    http.expectOne('/api/v1/state').flush(...refusal);
    http.expectOne('/api/v1/incidents').flush(...refusal);
    await calls;
    await settle();
    expect(go).toHaveBeenCalledExactlyOnceWith('/password');
    expect(router.url).toBe('/password');
    expect(auth.takeReturnUrl()).toBe('/incidents/inc-1');
  });

  it('stays where it is when only the role is too low', async () => {
    const { auth, http, router } = setup();
    await signedIn(auth, http);
    await router.navigateByUrl('/');
    const call = TestBed.inject(ApiClient).audit();
    http
      .expectOne('/api/v1/audit?limit=100')
      .flush(errorEnvelope('forbidden'), { status: 403, statusText: 'Forbidden' });
    await expect(call).rejects.toMatchObject({ code: 'forbidden' });
    expect(router.url).toBe('/');
    expect(auth.mustChangePassword()).toBe(false);
  });

  it('leaves a wrong password to the sign-in form', async () => {
    const { auth, http, router } = setup();
    const attempt = auth.signIn('ash', 'wrong');
    http.expectOne('/api/v1/auth/login').flush(...UNAUTHENTICATED);
    await expect(attempt).rejects.toMatchObject({ code: 'unauthenticated' });
    expect(auth.notice()).toBeNull();
    expect(router.url).toBe('/');
  });
});

describe('guards and ModeService', () => {
  it('sends people without a session to sign in and remembers where they were going', async () => {
    const { auth, http, router } = setup();
    const navigation = router.navigateByUrl('/incidents/inc-1');
    await settle();
    http.expectOne('/api/v1/auth/session').flush(null);
    await navigation;
    expect(router.url).toBe('/sign-in');
    expect(auth.takeReturnUrl()).toBe('/incidents/inc-1');
  });

  it('opens Live pages with a session, and skips the sign-in page', async () => {
    const { http, router } = setup();
    const navigation = router.navigateByUrl('/sign-in');
    await settle();
    http.expectOne('/api/v1/auth/session').flush(sessionFor('viewer'));
    await navigation;
    expect(router.url).toBe('/');
    expect(TestBed.inject(ModeService).mode()).toBe('live');
  });

  it('opens only the password page and Replay with a temporary password', async () => {
    const { auth, http, router } = setup();
    await signedIn(auth, http, true);
    await router.navigateByUrl('/incidents/inc-1');
    expect(router.url).toBe('/password');
    await router.navigateByUrl('/replays');
    expect(router.url).toBe('/replays');
    await router.navigateByUrl('/');
    expect(router.url).toBe('/password');
    // The first page the person wanted, not the last link they tried.
    expect(auth.takeReturnUrl()).toBe('/incidents/inc-1');
  });

  it('keeps that page in mind when the session ends before the password is changed', async () => {
    const { auth, http, router } = setup();
    await signedIn(auth, http, true);
    await router.navigateByUrl('/incidents/inc-1');
    auth.expire('/password');
    expect(auth.takeReturnUrl()).toBe('/incidents/inc-1');
  });

  it('asks people to sign in before they change the password', async () => {
    const { auth, http, router } = setup();
    const navigation = router.navigateByUrl('/password');
    await settle();
    http.expectOne('/api/v1/auth/session').flush(null);
    await navigation;
    expect(router.url).toBe('/sign-in');
    expect(auth.takeReturnUrl()).toBe('/password');
    await router.navigateByUrl('/password?mode=replay');
    expect(router.url).toBe('/replays');
  });

  it('shows the sign-in page when the server is away', async () => {
    const { http, router } = setup();
    const navigation = router.navigateByUrl('/');
    await settle();
    http.expectOne('/api/v1/auth/session').error(new ProgressEvent('error'));
    await settle();
    http.expectOne('/api/v1/auth/session').error(new ProgressEvent('error'));
    await navigation;
    expect(router.url).toBe('/sign-in');
  });

  it('needs no session for Replay, by path or by ?mode=replay', async () => {
    const { http, router } = setup();
    const mode = TestBed.inject(ModeService);
    await RouterTestingHarness.create('/replays/abc');
    expect(mode.mode()).toBe('replay');
    await router.navigateByUrl('/?mode=replay');
    expect(router.url).toBe('/replays');
    await router.navigateByUrl('/sign-in?mode=replay');
    expect(router.url).toBe('/replays');
    http.expectNone('/api/v1/auth/session');
  });

  it('switches modes by address', async () => {
    const { auth, http, router } = setup();
    await signedIn(auth, http);
    const mode = TestBed.inject(ModeService);
    await mode.switchTo('replay');
    expect(router.url).toBe('/replays');
    expect(mode.isReplay()).toBe(true);
    await mode.switchTo('live');
    expect(router.url).toBe('/');
    expect(mode.isReplay()).toBe(false);
  });

  it('is always Replay in the static build and never calls the server', async () => {
    const { http, router } = setup(true);
    const mode = TestBed.inject(ModeService);
    await router.navigateByUrl('/');
    expect(router.url).toBe('/replays');
    await router.navigateByUrl('/sign-in');
    await mode.switchTo('live');
    expect(router.url).toBe('/replays');
    expect(mode.mode()).toBe('replay');
    http.verify();
  });
});
