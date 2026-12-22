import { ChangeDetectionStrategy, Component } from '@angular/core';

/** What a list says when it has nothing. An action can follow the text inside the element. */
@Component({
  selector: 'app-empty-state',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div class="empty"><ng-content /></div>`,
})
export class EmptyState {}
