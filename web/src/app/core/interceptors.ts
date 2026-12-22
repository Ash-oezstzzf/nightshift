import { HttpErrorResponse, type HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { tap } from 'rxjs';
import { API_BASE, toProblem } from './api-client';
import { AuthService, PASSWORD_URL } from './auth.service';
import { ConnectionService } from './connection.service';

const isApi = (url: string): boolean => url.startsWith(`${API_BASE}/`);

/** Adds the session's CSRF token to every POST to our API, and to nothing else. */
export const csrfInterceptor: HttpInterceptorFn = (request, next) => {
  if (request.method !== 'POST' || !isApi(request.url)) return next(request);
  const token = inject(AuthService).csrfToken();
  return next(token ? request.clone({ setHeaders: { 'X-CSRF-Token': token } }) : request);
};

/** Here a 401 is an ordinary answer: the password was wrong. */
const EXPECTED_401 = [`${API_BASE}/auth/login`];

/**
 * Any other 401 means the session is gone: go to the sign-in page and say so. With a temporary password
 * the server refuses everything until it is replaced: go to the page for that.
 */
export const sessionInterceptor: HttpInterceptorFn = (request, next) => {
  if (!isApi(request.url) || EXPECTED_401.includes(request.url)) return next(request);
  const auth = inject(AuthService);
  const router = inject(Router);
  return next(request).pipe(
    tap({
      error: (error: unknown) => {
        // Several calls can fail together; only the first one still sees a session.
        if (error instanceof HttpErrorResponse && error.status === 401 && auth.session()) {
          auth.expire(router.url);
          void router.navigateByUrl('/sign-in');
        } else if (
          toProblem(error).code === 'password_change_required' &&
          auth.session() &&
          !auth.mustChangePassword()
        ) {
          auth.requirePasswordChange(router.url);
          void router.navigateByUrl(PASSWORD_URL);
        }
      },
    }),
  );
};

/** The connection's own checks, which must not trigger themselves. */
const CHECKS = [`${API_BASE}/health`, `${API_BASE}/ready`];

/** When any other call finds the server gone, the offline banner shows at once. */
export const offlineInterceptor: HttpInterceptorFn = (request, next) => {
  if (!isApi(request.url) || CHECKS.includes(request.url)) return next(request);
  const connection = inject(ConnectionService);
  return next(request).pipe(
    tap({
      error: (error: unknown) => {
        if (toProblem(error).code === 'offline') connection.reportFailure();
      },
    }),
  );
};
