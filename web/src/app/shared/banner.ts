import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { Icon, type IconName } from './icon';

export type BannerTone = 'warn' | 'bad' | 'info';

/**
 * A page-level message with its actions:
 * `<app-banner tone="bad">Text <button bannerAction>Try again</button></app-banner>`
 */
@Component({
  selector: 'app-banner',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  // The input is also an attribute of the element, and two nested alerts would be read out twice.
  host: { '[attr.role]': 'null' },
  template: `
    <div class="banner" [class]="'banner--' + tone()" [attr.role]="role()">
      <app-icon [name]="icon()" />
      <p class="banner__text"><ng-content /></p>
      <div class="banner__actions"><ng-content select="[bannerAction]" /></div>
    </div>
  `,
})
export class Banner {
  readonly tone = input<BannerTone>('info');
  /** "alert" interrupts a screen reader; "status" waits its turn. */
  readonly role = input<'alert' | 'status'>('status');
  protected readonly icon = computed<IconName>(() =>
    this.tone() === 'info' ? 'unknown' : this.tone() === 'bad' ? 'bad' : 'warn',
  );
}
