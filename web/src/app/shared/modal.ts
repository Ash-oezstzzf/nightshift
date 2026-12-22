import {
  DOCUMENT,
  DestroyRef,
  Directive,
  ElementRef,
  effect,
  inject,
  input,
  output,
} from '@angular/core';

/**
 * Drives a native `<dialog>`: opens it as a modal (the page behind becomes inert), moves focus to the
 * element marked `data-initial-focus`, and gives focus back to where it was when it closes. Escape and a
 * click on the backdrop ask to close through `dismissed`; the owner then sets `appModal` to false.
 */
@Directive({
  selector: 'dialog[appModal]',
  host: {
    '(cancel)': 'onCancel($event)',
    '(close)': 'onClose()',
    '(click)': 'onClick($event)',
  },
})
export class Modal {
  /** Whether the dialog is open. */
  readonly appModal = input.required<boolean>();
  /** While true, Escape and the backdrop do nothing (a request is running). */
  readonly locked = input(false);
  readonly dismissed = output();

  private readonly dialog = inject<ElementRef<HTMLDialogElement>>(ElementRef).nativeElement;
  private readonly document = inject(DOCUMENT);
  private returnTo: HTMLElement | null = null;

  constructor() {
    effect(() => {
      if (this.appModal()) this.open();
      else this.close();
    });
    inject(DestroyRef).onDestroy(() => this.close());
  }

  protected onCancel(event: Event): void {
    if (event.target !== this.dialog) return;
    event.preventDefault();
    if (!this.locked()) this.dismissed.emit();
  }

  /** The browser may close the dialog on a second Escape whatever we say; stay in step with it. */
  protected onClose(): void {
    if (!this.appModal()) return;
    if (this.locked()) {
      this.dialog.showModal();
    } else {
      this.restoreFocus();
      this.dismissed.emit();
    }
  }

  protected onClick(event: MouseEvent): void {
    if (event.target === this.dialog && !this.locked()) this.dismissed.emit();
  }

  private open(): void {
    if (this.dialog.open) return;
    const active = this.document.activeElement;
    this.returnTo = active instanceof HTMLElement ? active : null;
    this.dialog.showModal();
    this.dialog.querySelector<HTMLElement>('[data-initial-focus]')?.focus();
  }

  private close(): void {
    if (!this.dialog.open) return;
    this.dialog.close();
    this.restoreFocus();
  }

  private restoreFocus(): void {
    if (this.returnTo?.isConnected) this.returnTo.focus();
    this.returnTo = null;
  }
}
