import { ChangeDetectionStrategy, Component } from '@angular/core';
import { Skeleton } from '../../shared/skeleton';

/** Placeholder: the dashboard agent builds the shop view here. */
@Component({
  selector: 'app-dashboard-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Skeleton],
  template: `
    <div class="page">
      <h1>The shop</h1>
      <app-skeleton label="Loading the shop" shape="tile" [count]="4" />
    </div>
  `,
})
export class DashboardPage {}
