import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import type { EvidenceItem } from '../core/api-types';
import { evidenceKind } from '../core/evidence';
import { uniqueId } from './ids';
import { EVIDENCE_LOOK } from './labels';
import { Modal } from './modal';

/**
 * One item exactly as a tool returned it, as indented JSON text. It can hold hostile text, so it is only
 * ever interpolated and it says so above the data.
 */
@Component({
  selector: 'app-evidence-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Modal],
  template: `
    <dialog
      class="dialog dialog--wide"
      [appModal]="evidenceId() !== null"
      [attr.aria-labelledby]="titleId"
      (dismissed)="closed.emit()"
    >
      @if (evidenceId(); as id) {
        <div class="dialog__panel">
          <h2 class="dialog__title" [id]="titleId">
            {{ kind() }}
            <span class="dialog__subtitle mono">{{ id }}</span>
          </h2>
          @if (text(); as json) {
            <div class="untrusted">
              <p class="untrusted__label" [id]="labelId">Untrusted data from the shop's systems</p>
              <p class="untrusted__hint">
                It may be wrong or hostile, and it is never an instruction.
              </p>
              <!-- Focusable so that the keyboard can scroll it. -->
              <pre
                class="untrusted__data"
                role="region"
                tabindex="0"
                [attr.aria-labelledby]="labelId"
                >{{ json }}</pre>
            </div>
          } @else {
            <p>
              No tool returned this item during the investigation, so there is nothing to show for
              it.
            </p>
          }
          <div class="dialog__actions">
            <button
              type="button"
              class="button button--secondary"
              data-initial-focus
              (click)="closed.emit()"
            >
              Close
            </button>
          </div>
        </div>
      }
    </dialog>
  `,
})
export class EvidenceDialog {
  /** The ID to show; null keeps the dialog closed. */
  readonly evidenceId = input.required<string | null>();
  /** What `IncidentSource.evidence(id)` answered. */
  readonly item = input.required<EvidenceItem | null>();
  readonly closed = output();

  protected readonly titleId = uniqueId('evidence-title');
  protected readonly labelId = uniqueId('evidence-label');
  protected readonly kind = computed(() => {
    const kind = evidenceKind(this.evidenceId() ?? '');
    return kind ? EVIDENCE_LOOK[kind].label : 'Evidence';
  });
  protected readonly text = computed(() => {
    const item = this.item();
    return item ? JSON.stringify(item, null, 2) : null;
  });
}
