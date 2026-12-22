import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import type { IncidentSummary } from '../../core/api-types';
import { Icon } from '../../shared/icon';

/** Why the controls below it are unavailable, with a way to the running incident when that is why. */
@Component({
  selector: 'app-blocked-reason',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RouterLink],
  template: `
    <p class="reason">
      <app-icon name="unknown" />
      <span>
        {{ text() }}
        @if (running(); as incident) {
          <a [routerLink]="['/incidents', incident.id]">Open the running investigation</a>
        }
      </span>
    </p>
  `,
})
export class BlockedReason {
  readonly text = input.required<string>();
  readonly running = input<IncidentSummary | null>(null);
}
