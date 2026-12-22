import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { uniqueId } from './ids';
import { Modal } from './modal';

/**
 * Asks before something happens. The question is the title; put the details (and a note field, if any)
 * inside the element. Focus starts on Cancel, so a stray Enter confirms nothing.
 */
@Component({
  selector: 'app-confirm-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Modal],
  template: `
    <dialog
      class="dialog"
      [appModal]="open()"
      [locked]="busy()"
      [attr.aria-labelledby]="titleId"
      [attr.aria-describedby]="bodyId"
      (dismissed)="cancelled.emit()"
    >
      <div class="dialog__panel">
        <h2 class="dialog__title" [id]="titleId">{{ title() }}</h2>
        <div class="dialog__body" [id]="bodyId"><ng-content /></div>
        @if (error()) {
          <p class="field__error" role="alert">{{ error() }}</p>
        }
        <div class="dialog__actions">
          <button
            type="button"
            class="button button--secondary"
            data-initial-focus
            [disabled]="busy()"
            (click)="cancelled.emit()"
          >
            {{ cancelLabel() }}
          </button>
          <button
            type="button"
            class="button"
            [class]="tone() === 'danger' ? 'button--danger' : 'button--primary'"
            [disabled]="busy()"
            (click)="confirmed.emit()"
          >
            {{ confirmLabel() }}
          </button>
        </div>
      </div>
    </dialog>
  `,
})
export class ConfirmDialog {
  readonly open = input.required<boolean>();
  readonly title = input.required<string>();
  /** Says what happens, for example "Approve rollback". */
  readonly confirmLabel = input.required<string>();
  readonly cancelLabel = input('Cancel');
  readonly tone = input<'primary' | 'danger'>('primary');
  /** The request is running: both buttons and Escape wait for it. */
  readonly busy = input(false);
  readonly error = input<string | null>(null);
  readonly confirmed = output();
  /** Cancel, Escape or a click outside. */
  readonly cancelled = output();

  protected readonly titleId = uniqueId('confirm-title');
  protected readonly bodyId = uniqueId('confirm-body');
}
