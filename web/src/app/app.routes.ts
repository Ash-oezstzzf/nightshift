import type { Routes } from '@angular/router';
import { liveGuard, signInGuard } from './core/guards';

/**
 * The whole route table. Every page is loaded on demand. Path params arrive as inputs
 * (withComponentInputBinding): `id = input.required<string>()`.
 */
export const routes: Routes = [
  {
    path: 'sign-in',
    title: 'Sign in',
    canActivate: [signInGuard],
    loadComponent: () => import('./features/auth/sign-in.page').then((m) => m.SignInPage),
  },
  {
    path: '',
    pathMatch: 'full',
    title: 'Shop',
    canActivate: [liveGuard],
    loadComponent: () => import('./features/dashboard/dashboard.page').then((m) => m.DashboardPage),
  },
  {
    path: 'incidents/:id',
    title: 'Incident',
    canActivate: [liveGuard],
    loadComponent: () => import('./features/incident/incident.page').then((m) => m.IncidentPage),
  },
  {
    path: 'replays',
    title: 'Recorded runs',
    loadComponent: () => import('./features/replay/replay-list.page').then((m) => m.ReplayListPage),
  },
  {
    path: 'replays/:id',
    title: 'Recorded run',
    loadComponent: () => import('./features/replay/replay.page').then((m) => m.ReplayPage),
  },
  {
    path: '**',
    title: 'Page not found',
    loadComponent: () => import('./features/not-found/not-found.page').then((m) => m.NotFoundPage),
  },
];
