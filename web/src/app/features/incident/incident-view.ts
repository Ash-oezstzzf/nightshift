import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import type { IncidentSource } from '../../core/incident-source';
import { StatusPill } from '../../shared/status-pill';

/**
 * Placeholder: the incident agent builds the watch log, diagnosis, decision and postmortem here. It gets
 * a source and never asks which mode it is in.
 */
@Component({
  selector: 'app-incident-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill],
  template: `
    <h1>{{ source().title() }}</h1>
    @if (source().status(); as status) {
      <app-status-pill [status]="status" />
    }
  `,
})
export class IncidentView {
  readonly source = input.required<IncidentSource>();
}
