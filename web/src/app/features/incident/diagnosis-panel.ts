import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import type { IncidentSource } from '../../core/incident-source';
import { ConfidenceMeter } from '../../shared/confidence-meter';
import { EvidenceList } from '../../shared/evidence-list';
import { Icon } from '../../shared/icon';
import { categoryLabel } from '../../shared/labels';
import { INVALID_TWICE, validationSummary } from './words';

/** What the agent concluded, how sure it is, what it cites, and how the answer did in the checks. */
@Component({
  selector: 'app-diagnosis-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ConfidenceMeter, EvidenceList, Icon],
  template: `
    <section class="panel" aria-labelledby="diagnosis-title">
      <h2 class="panel__title" id="diagnosis-title">Diagnosis</h2>
      <div class="stack">
        @if (progress().diagnosis; as diagnosis) {
          @if (diagnosis.status === 'incident') {
            <dl class="facts">
              <div class="facts__row">
                <dt>Service</dt>
                <dd class="facts__main wrap">{{ diagnosis.root_cause.service }}</dd>
              </div>
              <div class="facts__row">
                <dt>Cause</dt>
                <dd class="facts__main wrap">{{ category() }}</dd>
              </div>
            </dl>
          } @else {
            <p class="facts__main">The agent found no incident.</p>
          }
          <div class="agent-text">
            <p class="agent-text__label">Written by the agent. Check it against the evidence.</p>
            <p class="wrap">{{ diagnosis.root_cause.summary }}</p>
          </div>
          <app-confidence-meter [value]="diagnosis.confidence" />
          <div class="stack stack--tight">
            <h3 class="part-title">Evidence</h3>
            <app-evidence-list
              [ids]="diagnosis.evidence"
              label="Evidence for the diagnosis"
              (activated)="evidence.emit($event)"
            />
          </div>
        } @else if (progress().validation?.ok === false) {
          <p class="wrap">{{ noFix() }} Nothing in the shop was changed.</p>
        } @else if (progress().error; as error) {
          <p class="facts__main">The run stopped before a diagnosis.</p>
          <p class="wrap">{{ error }}</p>
          <p>Nothing in the shop was changed.</p>
        } @else {
          <p class="soft">
            The diagnosis appears here when the agent has looked at enough evidence.
          </p>
        }
        @if (progress().validation; as report) {
          <div class="stack stack--tight">
            <h3 class="part-title">Checks</h3>
            <p class="verdict" [class]="report.ok ? 'verdict--ok' : 'verdict--bad'">
              <app-icon [name]="report.ok ? 'ok' : 'bad'" />
              <span>{{ summary() }}</span>
            </p>
            @for (attempt of attempts(); track attempt.title) {
              <p>{{ attempt.title }}</p>
              <ul class="data-list">
                @for (error of attempt.errors; track $index) {
                  <li class="wrap">{{ error }}</li>
                }
              </ul>
            }
          </div>
        }
      </div>
    </section>
  `,
})
export class DiagnosisPanel {
  readonly source = input.required<IncidentSource>();
  readonly evidence = output<string>();

  protected readonly progress = computed(() => this.source().progress());
  protected readonly category = computed(() =>
    categoryLabel(this.progress().diagnosis?.root_cause.category ?? ''),
  );
  protected readonly noFix = computed(() =>
    this.progress().validation?.retried
      ? INVALID_TWICE
      : 'No fix is offered because the answer failed the checks.',
  );
  protected readonly summary = computed(() => {
    const report = this.progress().validation;
    if (!report) return '';
    return report.ok
      ? `${validationSummary(report)} Every evidence ID it cites came from a tool.`
      : validationSummary(report);
  });
  protected readonly attempts = computed(() => {
    const report = this.progress().validation;
    return [
      { title: 'What was wrong with the first answer:', errors: report?.errors_first ?? [] },
      { title: 'What was wrong with the second answer:', errors: report?.errors_retry ?? [] },
    ].filter((attempt) => attempt.errors.length > 0);
  });
}
