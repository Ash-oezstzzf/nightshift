import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { IncidentSources } from '../../core/incident-source';
import { ownedSource } from '../../core/owned-source';
import { IncidentView } from '../incident/incident-view';

/** A recorded run: the same incident view on a replay source. The replay bar goes above it. */
@Component({
  selector: 'app-replay-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [IncidentView],
  template: `<div class="page"><app-incident-view [source]="source()" /></div>`,
})
export class ReplayPage {
  readonly id = input.required<string>();
  private readonly sources = inject(IncidentSources);
  protected readonly source = ownedSource(this.id, (id) => this.sources.replay(id));
}
