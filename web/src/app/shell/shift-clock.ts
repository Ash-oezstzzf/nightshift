import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ShiftClockService } from '../core/shift-clock.service';

/** The simulated time, large: with the watch log, the one bold element of the design. */
@Component({
  selector: 'app-shift-clock',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (clock.time(); as time) {
      <p class="clock num">
        <span class="visually-hidden">Simulated time </span>
        <span class="clock__time">{{ time }}</span>&ngsp;
        <span class="clock__tick">tick {{ clock.tick() }}</span>
      </p>
    }
  `,
})
export class ShiftClock {
  protected readonly clock = inject(ShiftClockService);
}
