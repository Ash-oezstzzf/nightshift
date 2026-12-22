import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import type { IncidentSource, ReplayControls } from '../../core/incident-source';
import type { ReplaySpeed } from '../../core/replay-player';
import { formatDate, formatElapsed } from '../../core/time';
import { Icon } from '../../shared/icon';
import { uniqueId } from '../../shared/ids';

const SPEEDS: readonly { value: ReplaySpeed; label: string }[] = [
  { value: 1, label: '1x' },
  { value: 2, label: '2x' },
  { value: 4, label: '4x' },
];

/** What is being replayed, and the controls to play it. */
@Component({
  selector: 'app-replay-bar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    <section class="panel replay-bar" aria-label="Replay controls">
      <div class="replay-bar__about">
        <p class="replay-bar__title wrap">{{ title() }}</p>
        <p class="soft">{{ state() }}</p>
      </div>
      <div class="replay-bar__controls">
        <button
          type="button"
          class="button button--primary replay-bar__play"
          [attr.aria-disabled]="canToggle() ? null : true"
          (click)="toggle()"
        >
          <app-icon [name]="playing() ? 'pause' : 'play'" />
          {{ playing() ? 'Pause' : 'Play' }}
        </button>
        <button
          type="button"
          class="button button--secondary"
          [attr.aria-disabled]="loaded() ? null : true"
          (click)="restart()"
        >
          <app-icon name="restart" />
          Restart
        </button>
        <fieldset class="speeds">
          <legend class="visually-hidden">Speed</legend>
          @for (speed of speeds; track speed.value) {
            <label class="speeds__option">
              <input
                type="radio"
                class="speeds__input"
                [name]="group"
                [value]="speed.value"
                [checked]="controls().speed() === speed.value"
                (change)="controls().setSpeed(speed.value)"
              />
              <span class="speeds__label">{{ speed.label }}</span>
            </label>
          }
        </fieldset>
      </div>
      <div class="replay-bar__progress">
        <progress
          class="progress"
          max="100"
          aria-label="Progress of the replay"
          [value]="percent()"
        ></progress>
        <p class="replay-bar__time num">{{ time() }}</p>
      </div>
    </section>
  `,
})
export class ReplayBar {
  readonly source = input.required<IncidentSource>();
  readonly controls = input.required<ReplayControls>();

  protected readonly speeds = SPEEDS;
  protected readonly group = uniqueId('speed');

  protected readonly loaded = computed(() => this.controls().file() !== null);
  protected readonly playing = computed(() => this.controls().state() === 'playing');
  protected readonly canToggle = computed(
    () => this.loaded() && ['playing', 'paused'].includes(this.controls().state()),
  );
  protected readonly title = computed(() => {
    const file = this.controls().file();
    if (!file) return 'Recorded run';
    return file.sample
      ? 'Sample run: made by hand to show the app. It is not a recorded model run.'
      : `Recorded run: ${file.model}, ${formatDate(file.recorded_at)}`;
  });
  protected readonly state = computed(() => {
    if (!this.loaded()) return 'Loading...';
    switch (this.controls().state()) {
      case 'playing':
        return 'Playing.';
      case 'paused':
        return 'Paused.';
      case 'awaiting_decision':
        return 'Waiting for you: approve or reject the fix.';
      case 'ended':
        return this.controls().endNote() ? 'Ended with your rejection.' : 'The run ended.';
    }
  });
  private readonly total = computed(() => this.controls().file()?.events.at(-1)?.at_ms ?? 0);
  protected readonly percent = computed(() => {
    const total = this.total();
    return total > 0 ? Math.min(100, Math.round((this.source().elapsedMs() / total) * 100)) : 0;
  });
  protected readonly time = computed(() => {
    const at = Math.min(this.source().elapsedMs(), this.total());
    return `${clock(at)} of ${clock(this.total())}`;
  });

  protected toggle(): void {
    if (!this.canToggle()) return;
    if (this.playing()) this.controls().pause();
    else this.controls().play();
  }

  protected restart(): void {
    if (this.loaded()) this.controls().restart();
  }
}

/** "2:41" */
const clock = (ms: number): string => formatElapsed(ms).slice(1);
