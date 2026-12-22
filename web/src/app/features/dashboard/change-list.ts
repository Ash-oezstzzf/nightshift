import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import type { Change } from '../../core/api-types';
import { tickToClock } from '../../core/time';
import { CHANGE_LABELS } from './words';

/** Changes to the shop, newest first. The summaries are written by people: text only. */
@Component({
  selector: 'app-change-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ol class="plain-list changes">
      @for (change of changes(); track change.id) {
        <li class="changes__item">
          <span class="changes__time num">{{ clock(change.tick) }}</span>
          <div class="changes__body">
            <p class="wrap">{{ change.summary }}</p>
            <p class="changes__meta wrap">
              {{ labels[change.kind] }}{{ change.service ? ' of ' + change.service : '' }} by
              {{ change.author }}
            </p>
          </div>
        </li>
      }
    </ol>
  `,
})
export class ChangeList {
  readonly changes = input.required<readonly Change[]>();
  protected readonly labels = CHANGE_LABELS;
  protected readonly clock = tickToClock;
}
