import { Injectable, computed, signal } from '@angular/core';
import { tickToClock } from './time';

/**
 * The simulated time in the header. Whoever learns a newer tick sets it: the dashboard from SimState,
 * the incident view from the incident's context and recovery check, a replay from its recorded state.
 */
@Injectable({ providedIn: 'root' })
export class ShiftClockService {
  private readonly current = signal<number | null>(null);

  readonly tick = this.current.asReadonly();
  readonly time = computed(() => {
    const tick = this.current();
    return tick === null ? null : tickToClock(tick);
  });

  set(tick: number): void {
    this.current.set(tick);
  }

  clear(): void {
    this.current.set(null);
  }
}
