import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { EvidenceChip } from './evidence-chip';

/** Evidence chips, the first few of them until the person asks for the rest. */
@Component({
  selector: 'app-evidence-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EvidenceChip],
  template: `
    @if (ids().length > 0) {
      <div class="chips">
        <ul class="chips__list" [attr.aria-label]="label()">
          @for (id of shown(); track id) {
            <li><app-evidence-chip [evidenceId]="id" (activated)="activated.emit($event)" /></li>
          }
        </ul>
        @if (ids().length > limit()) {
          <button
            type="button"
            class="button button--quiet button--small"
            [attr.aria-expanded]="expanded()"
            (click)="expanded.set(!expanded())"
          >
            {{ expanded() ? 'Show fewer' : 'Show ' + (ids().length - limit()) + ' more' }}
          </button>
        }
      </div>
    }
  `,
})
export class EvidenceList {
  readonly ids = input.required<readonly string[]>();
  readonly limit = input(6);
  readonly label = input('Evidence');
  readonly activated = output<string>();

  protected readonly expanded = signal(false);
  protected readonly shown = computed(() =>
    this.expanded() ? this.ids() : this.ids().slice(0, this.limit()),
  );
}
