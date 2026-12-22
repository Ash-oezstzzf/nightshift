import {
  ChangeDetectionStrategy,
  Component,
  DOCUMENT,
  DestroyRef,
  inject,
  input,
  signal,
} from '@angular/core';
import { AnnouncerService } from '../core/announcer.service';
import { Icon } from './icon';

const RESET_MS = 2_000;

/** Copies `text`; says so on the button and to screen readers. */
@Component({
  selector: 'app-copy-button',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    <button type="button" class="button button--quiet button--small" (click)="copy()">
      <app-icon name="copy" />
      {{ result() ?? label() }}
    </button>
  `,
})
export class CopyButton {
  readonly text = input.required<string>();
  readonly label = input('Copy');
  protected readonly result = signal<string | null>(null);

  private readonly document = inject(DOCUMENT);
  private readonly announcer = inject(AnnouncerService);
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
  }

  protected async copy(): Promise<void> {
    let result = 'Copied';
    try {
      const clipboard = this.document.defaultView?.navigator.clipboard;
      if (!clipboard) throw new Error('no clipboard');
      await clipboard.writeText(this.text());
    } catch {
      result = "Couldn't copy. Select the text instead.";
    }
    this.result.set(result);
    this.announcer.announce(result);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.result.set(null), RESET_MS);
  }
}
