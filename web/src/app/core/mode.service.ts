import { Injectable, InjectionToken, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, type UrlTree } from '@angular/router';
import { filter, map } from 'rxjs';
import { environment } from '../../environments/environment';

export type AppMode = 'live' | 'replay';

/** True in the static `pages` build. A token so tests can switch it. */
export const REPLAY_ONLY = new InjectionToken<boolean>('REPLAY_ONLY', {
  factory: () => environment.replayOnly,
});

export function isReplayTree(tree: UrlTree): boolean {
  const first = tree.root.children['primary']?.segments[0]?.path;
  return first === 'replays' || tree.queryParams['mode'] === 'replay';
}

/**
 * The mode is a function of the address, so it survives reloads, bookmarks and the Back button:
 * /replays... and ?mode=replay are Replay, everything else is Live.
 */
@Injectable({ providedIn: 'root' })
export class ModeService {
  private readonly router = inject(Router);
  readonly replayOnly = inject(REPLAY_ONLY);

  private readonly url = toSignal(
    this.router.events.pipe(
      filter((event) => event instanceof NavigationEnd),
      map((event) => event.urlAfterRedirects),
    ),
    { initialValue: this.router.url },
  );

  readonly mode = computed<AppMode>(() =>
    this.replayOnly || isReplayTree(this.router.parseUrl(this.url())) ? 'replay' : 'live',
  );
  readonly isReplay = computed(() => this.mode() === 'replay');

  /** Switches modes by going to that mode's home page. */
  switchTo(mode: AppMode): Promise<boolean> {
    return this.router.navigateByUrl(mode === 'replay' || this.replayOnly ? '/replays' : '/');
  }
}
