import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';
import { AuthService } from './auth.service';
import { REPLAY_ONLY } from './mode.service';

/**
 * Live pages need a session. `?mode=replay` (and the replay-only build) goes to the recorded runs,
 * which need none. When the server can't be reached the person lands on the sign-in page, where the
 * offline banner says so and offers the recorded runs.
 */
export const liveGuard: CanActivateFn = async (route, state) => {
  const router = inject(Router);
  const auth = inject(AuthService);
  if (inject(REPLAY_ONLY) || route.queryParamMap.get('mode') === 'replay') {
    return router.parseUrl('/replays');
  }
  const session = await auth.load().catch(() => null);
  if (session) return true;
  auth.rememberReturnUrl(state.url);
  return router.parseUrl('/sign-in');
};

/** The sign-in page is only for people who are not signed in, and only in Live mode. */
export const signInGuard: CanActivateFn = async (route) => {
  const router = inject(Router);
  const auth = inject(AuthService);
  if (inject(REPLAY_ONLY) || route.queryParamMap.get('mode') === 'replay') {
    return router.parseUrl('/replays');
  }
  if (auth.signedOut()) return true;
  const session = await auth.load().catch(() => null);
  return session ? router.parseUrl('/') : true;
};
