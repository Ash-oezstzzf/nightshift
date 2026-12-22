import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ModeService } from '../../core/mode.service';

@Component({
  selector: 'app-not-found-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    <div class="page">
      <h1>Page not found</h1>
      <p>Nothing is at this address. Check it for typing mistakes, or start again from here.</p>
      <div class="cluster">
        @if (!replayOnly) {
          <a class="button button--primary" routerLink="/">Go to the shop</a>
        }
        <a class="button button--secondary" routerLink="/replays">Watch a recorded run</a>
      </div>
    </div>
  `,
})
export class NotFoundPage {
  protected readonly replayOnly = inject(ModeService).replayOnly;
}
