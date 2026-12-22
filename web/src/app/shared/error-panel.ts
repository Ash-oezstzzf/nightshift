import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { type ApiProblem, describeProblem } from '../core/api-problem';
import { CopyButton } from './copy-button';
import { Icon } from './icon';

/** A failed request: what happened, what to do, and the request ID to quote. */
@Component({
  selector: 'app-error-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CopyButton, Icon],
  template: `
    <div class="error-panel" role="alert">
      <app-icon name="bad" />
      <div class="error-panel__body">
        <p class="error-panel__what">{{ what() ?? words().what }}</p>
        <p>{{ action() ?? words().action }}</p>
        @if (problem().requestId; as id) {
          <p class="error-panel__id">
            <span
              >Request ID <span class="mono">{{ id }}</span></span
            >
            <app-copy-button [text]="id" label="Copy ID" />
          </p>
        }
        @if (retryLabel(); as label) {
          <button type="button" class="button button--secondary" (click)="retry.emit()">
            {{ label }}
          </button>
        }
      </div>
    </div>
  `,
})
export class ErrorPanel {
  readonly problem = input.required<ApiProblem>();
  /** Replace the standard words when the page can be more specific. */
  readonly what = input<string | null>(null);
  readonly action = input<string | null>(null);
  /** Null hides the button. */
  readonly retryLabel = input<string | null>('Try again');
  readonly retry = output();
  protected readonly words = computed(() => describeProblem(this.problem()));
}
