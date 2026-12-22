import { DOCUMENT, DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { ApiClient, toProblem } from './api-client';
import type { ReadyStatus } from './api-types';

/** How often to look while everything is fine. */
export const POLL_MS = 15_000;
/** While the server is unreachable: 2, 4, 8, 16, then every 30 seconds. */
export const BACKOFF_MS: readonly number[] = [2_000, 4_000, 8_000, 16_000, 30_000];

export type ServerState = 'unknown' | 'online' | 'offline';

/** Watches whether the server answers and whether the model is there. The shell starts and stops it. */
@Injectable({ providedIn: 'root' })
export class ConnectionService {
  private readonly api = inject(ApiClient);
  private readonly document = inject(DOCUMENT);

  private readonly serverState = signal<ServerState>('unknown');
  private readonly readiness = signal<ReadyStatus | null>(null);
  private readonly busy = signal(false);
  private timer: ReturnType<typeof setTimeout> | null = null;
  private failures = 0;
  private running = false;
  private round = 0;

  readonly server = this.serverState.asReadonly();
  readonly ready = this.readiness.asReadonly();
  readonly checking = this.busy.asReadonly();
  readonly offline = computed(() => this.serverState() === 'offline');
  /** Ollama is not reachable or the model is not pulled: investigations can't start. */
  readonly modelMissing = computed(() => {
    const model = this.readiness()?.checks['model'];
    return this.serverState() === 'online' && model !== undefined && model !== 'ok';
  });
  /** The server answers but can't work safely (its simulator or audit log failed). */
  readonly notReady = computed(
    () => this.serverState() === 'online' && this.readiness()?.status === 'not_ready',
  );

  constructor() {
    const onVisible = (): void => {
      if (this.running && !this.document.hidden) void this.checkNow();
    };
    this.document.addEventListener('visibilitychange', onVisible);
    inject(DestroyRef).onDestroy(() => {
      this.document.removeEventListener('visibilitychange', onVisible);
      this.stop();
    });
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    void this.checkNow();
  }

  stop(): void {
    this.running = false;
    this.round++;
    this.busy.set(false);
    this.clearTimer();
  }

  /** A request could not reach the server: look now instead of at the next poll. */
  reportFailure(): void {
    if (this.running && !this.busy() && !this.offline()) void this.checkNow();
  }

  /** Checks right away ("Try again") and restarts the schedule from there. */
  async checkNow(): Promise<void> {
    this.clearTimer();
    const round = ++this.round;
    this.busy.set(true);
    let online = true;
    let ready: ReadyStatus | null = null;
    try {
      await this.api.health();
      ready = await this.api.ready();
    } catch (error) {
      // Any answer at all, even an error, means the server is there.
      online = toProblem(error).code !== 'offline';
    }
    if (round !== this.round) return; // stopped, or a newer check took over
    this.busy.set(false);
    this.failures = online ? 0 : this.failures + 1;
    this.serverState.set(online ? 'online' : 'offline');
    if (ready || !online) this.readiness.set(ready);
    this.schedule(online ? POLL_MS : BACKOFF_MS[Math.min(this.failures, BACKOFF_MS.length) - 1]);
  }

  private schedule(delay: number): void {
    if (!this.running) return;
    this.timer = setTimeout(() => {
      // A hidden tab waits; it checks as soon as it is visible again.
      if (this.document.hidden) this.schedule(delay);
      else void this.checkNow();
    }, delay);
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }
}
