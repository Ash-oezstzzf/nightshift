/**
 * jsdom has no modal dialogs. This adds the parts the app relies on: `open`, focus moving to the first
 * button, and Escape sending a `cancel` event that closes unless it is prevented.
 */
export function installDialog(): void {
  const proto = HTMLDialogElement.prototype;
  proto.showModal = function (this: HTMLDialogElement): void {
    this.setAttribute('open', '');
    this.querySelector<HTMLElement>('button')?.focus();
  };
  proto.close = function (this: HTMLDialogElement): void {
    if (!this.hasAttribute('open')) return;
    this.removeAttribute('open');
    this.dispatchEvent(new Event('close'));
  };
}

/** What the browser does when Escape is pressed in a modal dialog. */
export function pressEscape(dialog: HTMLDialogElement): void {
  if (dialog.dispatchEvent(new Event('cancel', { cancelable: true }))) dialog.close();
}
