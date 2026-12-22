import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { tickToClock } from '../core/time';
import { formatMetric, metricLabel } from './labels';

const WIDTH = 120;
const HEIGHT = 32;
/** Room for half the line's width at the top and bottom. */
const PAD = 2;
/** Changes smaller than this share of the first value read as steady. */
const STEADY = 0.15;

/** "Error rate 31%, up from 0.4% at 09:20". */
export function describeTrend(
  metric: string,
  values: readonly number[],
  endTick: number | null,
): string {
  const last = values.at(-1);
  const first = values[0];
  if (last === undefined || first === undefined) return `${metricLabel(metric)}: no data`;
  const now = `${metricLabel(metric)} ${formatMetric(metric, last)}`;
  const at = endTick === null ? '' : ` at ${tickToClock(endTick - values.length + 1)}`;
  const from = formatMetric(metric, first);
  const steady =
    Math.abs(last - first) <= Math.abs(first) * STEADY || from === formatMetric(metric, last);
  if (steady) return `${now}, steady since${at || ' the start'}`.replace('since at', 'since');
  return `${now}, ${last > first ? 'up' : 'down'} from ${from}${at}`;
}

/**
 * A small line chart. The part above `threshold` takes the tone's colour, and the threshold is a dashed
 * line once values come near it. Show the current value as text next to it.
 */
@Component({
  selector: 'app-sparkline',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg
      class="sparkline"
      [class]="'sparkline--' + tone()"
      [attr.viewBox]="viewBox"
      preserveAspectRatio="none"
      role="img"
      [attr.aria-label]="label()"
    >
      @if (thresholdY() !== null) {
        <line
          class="sparkline__threshold"
          x1="0"
          [attr.x2]="width"
          [attr.y1]="thresholdY()"
          [attr.y2]="thresholdY()"
        />
      }
      <polyline class="sparkline__line" [attr.points]="line()" />
      @for (part of anomalies(); track $index) {
        <polyline class="sparkline__anomaly" [attr.points]="part" />
      }
    </svg>
  `,
})
export class Sparkline {
  readonly metric = input.required<string>();
  /** One value per tick, oldest first. */
  readonly values = input.required<readonly number[]>();
  /** The tick of the last value, to say since when. */
  readonly endTick = input<number | null>(null);
  readonly threshold = input<number | null>(null);
  readonly tone = input<'warn' | 'bad'>('warn');

  protected readonly viewBox = `0 0 ${WIDTH} ${HEIGHT}`;
  protected readonly width = WIDTH;
  protected readonly label = computed(() =>
    describeTrend(this.metric(), this.values(), this.endTick()),
  );

  private readonly highest = computed(() => Math.max(0, ...this.values()));

  /** The threshold once a value comes near it: far below, it would only flatten the line. */
  private readonly shownThreshold = computed(() => {
    const threshold = this.threshold();
    return threshold !== null && this.highest() >= threshold / 2 ? threshold : null;
  });

  /** Steady values leave as much room above as below, so a flat line runs through the middle. */
  private readonly top = computed(() => {
    const lowest = Math.max(0, Math.min(...this.values()));
    const peak = Math.max(this.highest(), this.shownThreshold() ?? 0) * 1.1;
    return (this.values().length > 0 && Math.max(peak, this.highest() + lowest)) || 1;
  });

  private readonly points = computed(() => {
    const values = this.values();
    const step = WIDTH / Math.max(1, values.length - 1);
    // One value alone draws as a flat line.
    const drawn = values.length === 1 ? [values[0] ?? 0, values[0] ?? 0] : values;
    return drawn.map((value, i) => ({ value, at: `${round(i * step)},${round(this.y(value))}` }));
  });

  protected readonly line = computed(() =>
    this.points()
      .map((p) => p.at)
      .join(' '),
  );

  protected readonly thresholdY = computed(() => {
    const threshold = this.shownThreshold();
    return threshold === null ? null : round(this.y(threshold));
  });

  /** Runs of points above the threshold, each starting at the last normal point. */
  protected readonly anomalies = computed(() => {
    const threshold = this.threshold();
    if (threshold === null) return [];
    const parts: string[] = [];
    let run: string[] = [];
    this.points().forEach((point, i, all) => {
      if (point.value > threshold) {
        const before = all[i - 1];
        if (run.length === 0 && before) run.push(before.at);
        run.push(point.at);
      } else if (run.length > 0) {
        parts.push(run.join(' '));
        run = [];
      }
    });
    if (run.length > 0) parts.push(run.join(' '));
    return parts;
  });

  private y(value: number): number {
    return HEIGHT - PAD - (value / this.top()) * (HEIGHT - 2 * PAD);
  }
}

function round(value: number): number {
  return Math.round(value * 100) / 100;
}
