import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { toProblem } from '../../core/api-client';
import type { ApiProblem } from '../../core/api-problem';
import type { ReplayIndexEntry } from '../../core/api-types';
import { ReplayService } from '../../core/replay.service';
import { formatDate } from '../../core/time';
import { EmptyState } from '../../shared/empty-state';
import { ErrorPanel } from '../../shared/error-panel';
import { STATUS_LOOK } from '../../shared/labels';
import { Skeleton } from '../../shared/skeleton';
import { StatusPill } from '../../shared/status-pill';

/** The recorded runs to watch, with how each one ended. */
@Component({
  selector: 'app-replay-list-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EmptyState, ErrorPanel, RouterLink, Skeleton, StatusPill],
  template: `
    <div class="page">
      <div class="shop-head">
        <h1>Recorded runs</h1>
        <p class="soft">
          Watch the agent investigate an incident, step by step. No server or model is needed, and
          you decide about the fix.
        </p>
      </div>
      @if (problem(); as problem) {
        <app-error-panel
          [problem]="problem"
          [what]="what(problem)"
          action="Check your connection, then try again."
          (retry)="load()"
        />
      } @else if (runs(); as runs) {
        @if (runs.length === 0) {
          <app-empty-state><p>No recorded runs yet.</p></app-empty-state>
        } @else {
          @if (samples(); as text) {
            <p class="replay-note">{{ text }}</p>
          }
          <ul class="plain-list runs">
            @for (run of runs; track run.id) {
              <li class="panel run">
                <h2 class="run__title">
                  <a class="run__link wrap" [routerLink]="['/replays', run.id]">{{ run.title }}</a>
                </h2>
                @if (run.description) {
                  <p class="wrap">{{ run.description }}</p>
                }
                <div class="cluster run__facts">
                  <app-status-pill [status]="run.outcome" />
                  <p class="soft num wrap">{{ about(run) }}</p>
                </div>
              </li>
            }
          </ul>
        }
      } @else {
        <app-skeleton label="Loading the recorded runs" shape="tile" [count]="4" />
      }
    </div>
  `,
})
export class ReplayListPage {
  private readonly replays = inject(ReplayService);

  protected readonly runs = signal<readonly ReplayIndexEntry[] | null>(null);
  protected readonly problem = signal<ApiProblem | null>(null);
  protected readonly samples = computed(() => {
    const runs = this.runs() ?? [];
    const samples = runs.filter((run) => run.sample).length;
    if (samples === 0) return null;
    return samples === runs.length
      ? 'These runs are samples, made by hand to show the app. They are not recorded model runs.'
      : 'Runs marked "Sample" were made by hand to show the app. They are not recorded model runs.';
  });

  constructor() {
    void this.load();
  }

  protected what(problem: ApiProblem): string {
    return problem.code === 'offline' ? problem.message : "The list of runs can't be read.";
  }

  protected about(run: ReplayIndexEntry): string {
    return run.sample
      ? 'Sample, not a recorded model run'
      : `${run.model}, ${formatDate(run.recorded_at)}`;
  }

  protected async load(): Promise<void> {
    this.problem.set(null);
    this.runs.set(null);
    try {
      const runs = await this.replays.index();
      this.runs.set(runs.filter((run) => Object.hasOwn(STATUS_LOOK, run.outcome)));
    } catch (error) {
      this.problem.set(toProblem(error));
    }
  }
}
