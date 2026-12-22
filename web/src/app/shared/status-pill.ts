import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { Icon } from './icon';
import { type AnyStatus, STATUS_LOOK } from './labels';

/** A service, incident or alert status: icon and exact label on the status's soft colour. */
@Component({
  selector: 'app-status-pill',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    <span class="pill" [class]="'pill--' + look().tone">
      <app-icon [name]="look().icon" />
      <span class="pill__label">{{ look().label }}</span>
    </span>
  `,
})
export class StatusPill {
  readonly status = input.required<AnyStatus>();
  protected readonly look = computed(() => STATUS_LOOK[this.status()]);
}
