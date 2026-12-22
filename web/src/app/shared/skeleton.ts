import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/**
 * Placeholder blocks while something loads, sized like the content. `label` is what a screen reader
 * hears, for example "Loading incidents".
 */
@Component({
  selector: 'app-skeleton',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p class="visually-hidden" role="status">{{ label() }}</p>
    <div class="skeleton" aria-hidden="true">
      @for (block of blocks(); track block) {
        <span class="skeleton__block" [class]="'skeleton__block--' + shape()"></span>
      }
    </div>
  `,
})
export class Skeleton {
  readonly label = input.required<string>();
  readonly count = input(3);
  /** `line`: a line of text; `row`: a list row; `tile`: a service tile; `panel`: a whole panel. */
  readonly shape = input<'line' | 'row' | 'tile' | 'panel'>('line');
  protected readonly blocks = computed(() => Array.from({ length: this.count() }, (_, i) => i));
}
