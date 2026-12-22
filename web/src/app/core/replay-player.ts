import { signal } from '@angular/core';
import type { IncidentEvent } from './api-types';

export type ReplaySpeed = 1 | 2 | 4 | 'instant';
export type ReplayState = 'paused' | 'playing' | 'awaiting_decision' | 'ended';

/** How often the elapsed time moves while playing. */
const TICK_MS = 250;

/**
 * Plays recorded events by their `at_ms`. It stops at `approval.requested` at every speed: a person has
 * to approve or reject, exactly as in Live mode.
 */
export class ReplayPlayer {
  private readonly played = signal<readonly IncidentEvent[]>([]);
  private readonly current = signal<ReplayState>('paused');
  private readonly rate = signal<ReplaySpeed>(1);
  private readonly position = signal(0);
  private readonly wasRejected = signal(false);

  readonly events = this.played.asReadonly();
  readonly state = this.current.asReadonly();
  readonly speed = this.rate.asReadonly();
  /** Milliseconds of recorded time played so far. */
  readonly positionMs = this.position.asReadonly();
  /** True after `reject()`: the recording stops there. */
  readonly rejected = this.wasRejected.asReadonly();

  private eventTimer: ReturnType<typeof setTimeout> | null = null;
  private ticker: ReturnType<typeof setInterval> | null = null;
  private anchorPosition = 0;
  private anchorTime = 0;

  constructor(private readonly recording: readonly IncidentEvent[]) {}

  play(): void {
    if (this.current() !== 'paused') return;
    this.current.set('playing');
    this.run();
  }

  pause(): void {
    if (this.current() !== 'playing') return;
    this.hold();
    this.current.set('paused');
  }

  /** Back to the start, playing. */
  restart(): void {
    this.stopTimers();
    this.played.set([]);
    this.position.set(0);
    this.wasRejected.set(false);
    this.current.set('playing');
    this.run();
  }

  setSpeed(speed: ReplaySpeed): void {
    const playing = this.current() === 'playing';
    if (playing) this.hold();
    this.rate.set(speed);
    if (playing) this.run();
  }

  /** Continues with what the recording holds after the approval. False when nothing is waiting. */
  approve(): boolean {
    if (this.current() !== 'awaiting_decision') return false;
    this.current.set('playing');
    this.run();
    return true;
  }

  /** Ends the replay: the recording continued with an approval, so there is nothing to play. */
  reject(): boolean {
    if (this.current() !== 'awaiting_decision') return false;
    this.wasRejected.set(true);
    this.current.set('ended');
    return true;
  }

  dispose(): void {
    this.stopTimers();
  }

  private run(): void {
    this.anchorPosition = this.position();
    this.anchorTime = Date.now();
    this.ticker = setInterval(() => this.position.set(this.now()), TICK_MS);
    this.advance();
  }

  private now(): number {
    const rate = this.rate();
    if (rate === 'instant') return Number.POSITIVE_INFINITY;
    return this.anchorPosition + (Date.now() - this.anchorTime) * rate;
  }

  /** Emits every event that is due, then waits for the next one. */
  private advance(): void {
    const due = this.now();
    const batch: IncidentEvent[] = [];
    let index = this.played().length;
    let next = this.recording[index];
    while (next && next.at_ms <= due) {
      batch.push(next);
      next = this.recording[++index];
      if (batch.at(-1)?.type === 'approval.requested') break;
    }
    const last = batch.at(-1);
    if (last) this.played.update((events) => [...events, ...batch]);

    if (last?.type === 'approval.requested' && next) this.finish('awaiting_decision', last.at_ms);
    else if (!next) this.finish('ended', this.recording.at(-1)?.at_ms ?? 0);
    else if (last) this.position.set(due);

    if (this.current() !== 'playing' || !next) return;
    const rate = this.rate();
    const wait = rate === 'instant' ? 0 : (next.at_ms - due) / rate;
    this.eventTimer = setTimeout(() => this.advance(), Math.ceil(wait));
  }

  private finish(state: ReplayState, position: number): void {
    this.stopTimers();
    this.position.set(position);
    this.current.set(state);
  }

  private hold(): void {
    const now = this.now();
    if (Number.isFinite(now)) this.position.set(now);
    this.stopTimers();
  }

  private stopTimers(): void {
    if (this.eventTimer !== null) clearTimeout(this.eventTimer);
    if (this.ticker !== null) clearInterval(this.ticker);
    this.eventTimer = null;
    this.ticker = null;
  }
}
