import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { IncidentSources } from '../../core/incident-source';
import { ownedSource } from '../../core/owned-source';
import { IncidentView } from './incident-view';

/** An incident in Live mode: opens the live source and hands it to the view. */
@Component({
  selector: 'app-incident-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [IncidentView],
  template: `<div class="page"><app-incident-view [source]="source()" /></div>`,
})
export class IncidentPage {
  readonly id = input.required<string>();
  private readonly sources = inject(IncidentSources);
  protected readonly source = ownedSource(this.id, (id) => this.sources.live(id));
}
