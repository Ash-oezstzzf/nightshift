import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import type { IncidentSource } from '../../core/incident-source';
import { CopyButton } from '../../shared/copy-button';
import { EvidenceList } from '../../shared/evidence-list';

/** The postmortem as text sections. Its Markdown is only ever copied, never rendered. */
@Component({
  selector: 'app-postmortem-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CopyButton, EvidenceList],
  template: `
    @if (source().progress().postmortem; as postmortem) {
      <section class="panel" aria-labelledby="postmortem-title">
        <div class="postmortem__head">
          <h2 class="panel__title" id="postmortem-title">Postmortem</h2>
          <app-copy-button [text]="postmortem.markdown" label="Copy as Markdown" />
        </div>
        <div class="stack postmortem">
          <div class="stack stack--tight">
            <h3 class="wrap">{{ postmortem.title }}</h3>
            <p class="agent-text__label">
              {{
                postmortem.written_by === 'model'
                  ? 'Written by the agent. Check it against the evidence.'
                  : 'Filled in from the record, because the agent gave no usable text.'
              }}
              The timeline comes from the record.
            </p>
          </div>
          <p class="wrap">{{ postmortem.summary }}</p>
          <div>
            <h4>Timeline</h4>
            <ol class="plain-list timeline">
              @for (entry of timeline(); track $index) {
                <li class="timeline__item">
                  <span class="timeline__time num">{{ entry.clock }}</span>
                  <div class="stack stack--tight">
                    <p class="wrap">{{ entry.event }}</p>
                    <app-evidence-list
                      [ids]="entry.evidence"
                      [limit]="2"
                      [label]="'Evidence for ' + entry.clock"
                      (activated)="evidence.emit($event)"
                    />
                  </div>
                </li>
              }
            </ol>
          </div>
          @for (part of parts(); track part.title) {
            <div>
              <h4>{{ part.title }}</h4>
              <p class="wrap">{{ part.text }}</p>
            </div>
          }
          @if (postmortem.follow_ups.length > 0) {
            <div>
              <h4>Follow-ups</h4>
              <ul class="bullets">
                @for (item of postmortem.follow_ups; track $index) {
                  <li class="wrap">{{ item }}</li>
                }
              </ul>
            </div>
          }
        </div>
      </section>
    }
  `,
})
export class PostmortemPanel {
  readonly source = input.required<IncidentSource>();
  readonly evidence = output<string>();

  /** Evidence no tool returned (the fix's own change, the recovery window) has nothing to open. */
  protected readonly timeline = computed(() =>
    (this.source().progress().postmortem?.timeline ?? []).map((entry) => ({
      ...entry,
      evidence: entry.evidence.filter((id) => this.source().evidence(id) !== null),
    })),
  );
  protected readonly parts = computed(() => {
    const postmortem = this.source().progress().postmortem;
    if (!postmortem) return [];
    return [
      { title: 'Impact', text: postmortem.impact },
      { title: 'Root cause', text: postmortem.root_cause },
      { title: 'Fix', text: postmortem.fix },
    ];
  });
}
