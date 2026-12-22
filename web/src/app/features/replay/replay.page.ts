import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { IncidentSources } from '../../core/incident-source';
import { ownedSource } from '../../core/owned-source';
import { IncidentView } from '../incident/incident-view';
import { Skeleton } from '../../shared/skeleton';
import { ReplayBar } from './replay-bar';

/** A recorded run: the replay bar above the same incident view that Live uses. */
@Component({
  selector: 'app-replay-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [IncidentView, ReplayBar, Skeleton],
  template: `
    <div class="page">
      @if (source().connection() === 'connecting') {
        <h1 class="visually-hidden">Loading the recorded run</h1>
        <app-skeleton label="Loading the recorded run" shape="panel" [count]="2" />
      } @else {
        @if (source().connection() !== 'failed' && source().replay; as controls) {
          <app-replay-bar [source]="source()" [controls]="controls" />
        }
        <app-incident-view [source]="source()" />
      }
    </div>
  `,
})
export class ReplayPage {
  readonly id = input.required<string>();
  private readonly sources = inject(IncidentSources);
  protected readonly source = ownedSource(this.id, (id) => this.sources.replay(id));
}
