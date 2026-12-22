import { Injectable, signal } from '@angular/core';

/** The gap lets a screen reader notice a repeated message as a change. */
const CLEAR_MS = 60;

/**
 * The app's one polite live region. Messages that arrive together are read as one, in order. Errors do
 * not go here: they use role="alert" where they are shown.
 */
@Injectable({ providedIn: 'root' })
export class AnnouncerService {
  private readonly text = signal('');
  private queue: string[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;

  /** Rendered by the shell in the aria-live region. */
  readonly message = this.text.asReadonly();

  announce(message: string): void {
    this.queue.push(message);
    if (this.timer !== null) return;
    this.text.set('');
    this.timer = setTimeout(() => {
      this.text.set(this.queue.join(' '));
      this.queue = [];
      this.timer = null;
    }, CLEAR_MS);
  }
}
