import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { uniqueId } from './ids';

/** The agent's confidence (0 to 1) as text and as a bar. */
@Component({
  selector: 'app-confidence-meter',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="meter">
      <span class="meter__label" [id]="id">{{ label() }}</span>&ngsp;
      <meter
        class="meter__bar"
        min="0"
        max="100"
        [value]="percent()"
        [attr.aria-labelledby]="id"
        [attr.aria-valuetext]="percent() + '%'"
      ></meter>
      <span class="meter__value num" aria-hidden="true">{{ percent() }}%</span>
    </div>
  `,
})
export class ConfidenceMeter {
  readonly value = input.required<number>();
  readonly label = input('Confidence');
  protected readonly id = uniqueId('meter');
  protected readonly percent = computed(() =>
    Math.round(Math.min(1, Math.max(0, this.value())) * 100),
  );
}
