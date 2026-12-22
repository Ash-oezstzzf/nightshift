import { signal } from '@angular/core';
import { toProblem } from '../../core/api-client';
import type { ApiProblem } from '../../core/api-problem';

/**
 * One thing the page loads. The last good value stays while a newer one loads or fails, and an answer
 * that a later call or value overtook is dropped.
 */
export class Loadable<T> {
  private readonly current = signal<T | null>(null);
  private readonly failure = signal<ApiProblem | null>(null);
  private readonly answered = signal(false);
  private round = 0;

  readonly value = this.current.asReadonly();
  /** Why the latest load failed; null after a good answer. */
  readonly problem = this.failure.asReadonly();
  /** True once the first answer, good or bad, is here. */
  readonly settled = this.answered.asReadonly();

  constructor(
    private readonly fetch: () => Promise<T>,
    private readonly onValue: (value: T) => void = () => undefined,
  ) {}

  async load(): Promise<void> {
    const round = ++this.round;
    try {
      const value = await this.fetch();
      if (round === this.round) this.accept(value);
    } catch (error) {
      if (round !== this.round) return;
      this.failure.set(toProblem(error));
      this.answered.set(true);
    }
  }

  /** Starts over after a failure: with nothing to show yet, the page may show its placeholder again. */
  restart(): Promise<void> {
    if (this.current() === null) {
      this.failure.set(null);
      this.answered.set(false);
    }
    return this.load();
  }

  /** A newer value from somewhere else, such as the answer to a change. */
  set(value: T): void {
    this.round++;
    this.accept(value);
  }

  /** Ignores answers that are still on their way. */
  cancel(): void {
    this.round++;
  }

  private accept(value: T): void {
    this.current.set(value);
    this.failure.set(null);
    this.answered.set(true);
    this.onValue(value);
  }
}
