import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  untracked,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { AnnouncerService } from '../../core/announcer.service';
import { ApiProblem } from '../../core/api-problem';
import type { IncidentSource } from '../../core/incident-source';
import { formatElapsed } from '../../core/time';
import { ErrorPanel } from '../../shared/error-panel';
import { EvidenceDialog } from '../../shared/evidence-dialog';
import { Icon } from '../../shared/icon';
import { Skeleton } from '../../shared/skeleton';
import { StatusPill } from '../../shared/status-pill';
import { formatMoment } from '../dashboard/words';
import { DecisionPanel } from './decision-panel';
import { DiagnosisPanel } from './diagnosis-panel';
import { type Heard, heardSoFar, newsSince } from './incident-news';
import { PostmortemPanel } from './postmortem-panel';
import { RecoveryPanel } from './recovery-panel';
import { WatchLog } from './watch-log';

/** Past events arrive in one burst. The page waits this long after the first, then shows them at once. */
export const SETTLE_MS = 120;
/** News that arrives within this time is read out together. */
export const NEWS_MS = 300;

/** One incident, Live or recorded: the watch log beside the diagnosis, the decision and what followed. */
@Component({
  selector: 'app-incident-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DecisionPanel,
    DiagnosisPanel,
    ErrorPanel,
    EvidenceDialog,
    Icon,
    PostmortemPanel,
    RecoveryPanel,
    RouterLink,
    Skeleton,
    StatusPill,
    WatchLog,
  ],
  template: `
    <div class="incident-head">
      <a class="button button--quiet incident-head__back" [routerLink]="home().url">
        <app-icon name="back" />
        {{ home().label }}
      </a>
      <h1 class="incident-head__title wrap">{{ heading() }}</h1>
      @if (ready() && source().status(); as status) {
        <div class="incident-head__facts">
          <app-status-pill [status]="status" />
          <p class="incident-head__elapsed num">
            <span class="visually-hidden">Elapsed time </span>{{ elapsed() }}
          </p>
          @if (status === 'awaiting_approval') {
            <button
              type="button"
              class="button button--secondary incident-head__jump"
              (click)="toDecision()"
            >
              Go to the decision
            </button>
          }
        </div>
        <p class="incident-head__opened soft">{{ opened() }}</p>
      } @else if (!failure()) {
        <!-- Keeps the place of the status and the line below it, so the log doesn't move when they come. -->
        <div class="incident-head__facts" aria-hidden="true"></div>
        <p class="incident-head__opened" aria-hidden="true">&nbsp;</p>
      }
    </div>
    @if (failure(); as failure) {
      <app-error-panel
        [problem]="failure.problem"
        [what]="failure.what"
        [action]="failure.action"
        [retryLabel]="failure.retry"
        (retry)="source().retry()"
      />
    }
    @if (ready()) {
      <div class="columns">
        <app-watch-log
          [source]="source()"
          (evidence)="openEvidence.set($event)"
          (decide)="toDecision()"
        />
        <aside class="incident-side" aria-label="Diagnosis and decision">
          <app-diagnosis-panel
            [class.incident-side__pending]="!concluded()"
            [source]="source()"
            (evidence)="openEvidence.set($event)"
          />
          <app-decision-panel [source]="source()" />
          @if (unfixed()) {
            <section class="panel" aria-labelledby="no-fix-title">
              <h2 class="panel__title" id="no-fix-title">Proposed fix</h2>
              <p>The agent proposes no fix, so nothing in the shop was changed.</p>
            </section>
          }
          @if (progress().verification; as verification) {
            <app-recovery-panel
              [verification]="verification"
              (evidence)="openEvidence.set($event)"
            />
          }
          <app-postmortem-panel [source]="source()" (evidence)="openEvidence.set($event)" />
        </aside>
      </div>
    } @else if (!failure()) {
      <div class="columns">
        <div class="panel"><app-skeleton [label]="loading()" shape="row" [count]="6" /></div>
        <div class="incident-side__pending skeleton" aria-hidden="true">
          <span class="skeleton__block skeleton__block--panel"></span>
        </div>
      </div>
    }
    <app-evidence-dialog
      [evidenceId]="openEvidence()"
      [item]="item()"
      (closed)="openEvidence.set(null)"
    />
  `,
})
export class IncidentView {
  readonly source = input.required<IncidentSource>();

  private readonly announcer = inject(AnnouncerService);
  private readonly decision = viewChild(DecisionPanel);

  protected readonly progress = computed(() => this.source().progress());
  /** The first burst of events is in. */
  protected readonly ready = linkedSignal({ source: this.source, computation: () => false });
  protected readonly openEvidence = linkedSignal<IncidentSource, string | null>({
    source: this.source,
    computation: () => null,
  });
  protected readonly item = computed(() => {
    const id = this.openEvidence();
    return id === null ? null : this.source().evidence(id);
  });

  protected readonly recorded = computed(() => this.source().mode === 'replay');
  protected readonly home = computed(() =>
    this.recorded() ? { url: '/replays', label: 'Recorded runs' } : { url: '/', label: 'Shop' },
  );
  private readonly noun = computed(() => (this.recorded() ? 'recorded run' : 'incident'));
  protected readonly loading = computed(() => `Loading the ${this.noun()}`);
  protected readonly elapsed = computed(() => formatElapsed(this.source().elapsedMs()));

  /** The agent has an answer, or will have none. */
  protected readonly concluded = computed(() => {
    const { diagnosis, validation, error } = this.progress();
    return diagnosis !== null || validation !== null || error !== null;
  });
  /** An incident was found, but the agent offers nothing to run. */
  protected readonly unfixed = computed(() => {
    const { diagnosis, proposal, closed } = this.progress();
    return closed && diagnosis?.status === 'incident' && proposal === null;
  });
  protected readonly opened = computed(() => {
    const { context } = this.progress();
    const record = this.source().record();
    const shop = context ? `Opened at ${context.clock} in the shop.` : '';
    return record
      ? `${shop} Started by ${record.started_by} on ${formatMoment(record.opened_at)}.`
      : shop;
  });

  protected readonly failure = computed(() => {
    if (this.source().connection() !== 'failed') return null;
    const problem =
      this.source().problem() ??
      new ApiProblem({ status: 0, code: 'unknown', message: 'The updates stopped.' });
    // The server answers an ID it can't read with a validation error; for a person both mean "not there".
    if (problem.code === 'not_found' || problem.code === 'validation_error') {
      return {
        problem,
        missing: true,
        retry: null,
        ...(this.recorded()
          ? {
              what: "There's no recorded run at this address.",
              action: 'Go back to the recorded runs and pick one from the list.',
            }
          : {
              what: "There's no incident at this address.",
              action:
                'Incidents are cleared when the server restarts. Go back to the shop and pick one from the list.',
            }),
      };
    }
    if (problem.code === 'bad_recording') {
      return { problem, missing: false, what: null, action: null, retry: null };
    }
    const cut = this.progress().status !== null;
    return {
      problem,
      missing: false,
      what: cut ? 'The live updates stopped. What you see may be out of date.' : null,
      action: cut ? 'Try again to pick up where it left off.' : null,
      retry: 'Try again',
    };
  });
  protected readonly heading = computed(() => {
    if (this.ready()) return this.source().title();
    const failure = this.failure();
    if (!failure) return this.loading();
    const noun = this.recorded() ? 'Recorded run' : 'Incident';
    return failure.missing ? `${noun} not found` : `${noun} not available`;
  });

  private heard: Heard | null = null;
  private newsTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    effect((onCleanup) => {
      if (this.source().status() === null || untracked(this.ready)) return;
      const timer = setTimeout(() => this.ready.set(true), SETTLE_MS);
      onCleanup(() => clearTimeout(timer));
    });
    // Another incident on the same page: nothing about it was read out yet.
    effect(() => {
      this.source();
      this.heard = null;
    });
    effect(() => {
      if (!this.ready()) return;
      heardSoFar(this.source()); // what the news depends on
      this.newsTimer ??= setTimeout(() => this.tellNews(), NEWS_MS);
    });
    inject(DestroyRef).onDestroy(() => {
      if (this.newsTimer !== null) clearTimeout(this.newsTimer);
    });
  }

  protected toDecision(): void {
    this.decision()?.focusTitle();
  }

  private tellNews(): void {
    this.newsTimer = null;
    if (!this.ready()) return;
    const news = newsSince(this.heard, this.source());
    this.heard = heardSoFar(this.source());
    if (news) this.announcer.announce(news);
  }
}
