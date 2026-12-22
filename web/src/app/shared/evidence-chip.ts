import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { evidenceKind } from '../core/evidence';
import { Icon } from './icon';
import { EVIDENCE_LOOK } from './labels';

/** An evidence ID as a button that opens the item. */
@Component({
  selector: 'app-evidence-chip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    <button
      type="button"
      class="chip"
      [title]="look().label"
      (click)="activated.emit(evidenceId())"
    >
      <app-icon [name]="look().icon" />
      <span class="visually-hidden">{{ look().label }} </span>
      <span class="chip__id">
        @for (part of parts(); track $index) {
          <wbr /><span>{{ part }}</span>
        }
      </span>
    </button>
  `,
})
export class EvidenceChip {
  readonly evidenceId = input.required<string>();
  readonly activated = output<string>();

  /** Split after its separators: a narrow chip breaks there first, not in the middle of a word. */
  protected readonly parts = computed(
    () => this.evidenceId().match(/[^:_#]*[:_#]+|[^:_#]+/g) ?? [],
  );

  protected readonly look = computed(() => {
    const kind = evidenceKind(this.evidenceId());
    return kind ? EVIDENCE_LOOK[kind] : ({ label: 'Evidence', icon: 'unknown' } as const);
  });
}
