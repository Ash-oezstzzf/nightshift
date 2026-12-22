import { ChangeDetectionStrategy, Component } from '@angular/core';
import { Skeleton } from '../../shared/skeleton';

/** Placeholder: the list of recorded runs. */
@Component({
  selector: 'app-replay-list-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Skeleton],
  template: `
    <div class="page">
      <h1>Recorded runs</h1>
      <app-skeleton label="Loading the recorded runs" shape="row" />
    </div>
  `,
})
export class ReplayListPage {}
