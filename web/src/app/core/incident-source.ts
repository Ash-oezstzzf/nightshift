import { Injectable, type Signal, computed, inject, signal } from '@angular/core';
import { ApiClient, toProblem } from './api-client';
import { ApiProblem } from './api-problem';
import type {
  AlertContext,
  DecisionRequest,
  EvidenceItem,
  IncidentEvent,
  IncidentRecord,
  IncidentStatus,
  ReplayFile,
  SimState,
} from './api-types';
import { type EventStream, EventStreamService, type StreamStatus } from './event-stream.service';
import { collectEvidence } from './evidence';
import { type IncidentProgress, progressOf } from './incident-progress';
import type { AppMode } from './mode.service';
import { ReplayPlayer, type ReplaySpeed, type ReplayState } from './replay-player';
import { ReplayService } from './replay.service';

export type Decision = 'approved' | 'rejected';
export type DecisionResult = { ok: true; decision: Decision } | { ok: false; problem: ApiProblem };

/** Controls and facts that only a recorded run has. */
export interface ReplayControls {
  /** What was recorded: model, date, title ... Null until the file has loaded. */
  readonly file: Signal<ReplayFile | null>;
  readonly state: Signal<ReplayState>;
  readonly speed: Signal<ReplaySpeed>;
  /** The recorded shop: before the investigation, then after the recovery check. */
  readonly shop: Signal<SimState | null>;
  /** Set after a rejection: why the replay ends there. */
  readonly endNote: Signal<string | null>;
  play(): void;
  pause(): void;
  restart(): void;
  setSpeed(speed: ReplaySpeed): void;
}

/** One incident to watch and decide on. The incident view works the same whichever kind it gets. */
export interface IncidentSource {
  readonly mode: AppMode;
  /** The incident ID (Live) or the replay ID. */
  readonly id: string;
  readonly title: Signal<string>;
  readonly events: Signal<readonly IncidentEvent[]>;
  /** The events folded into steps, diagnosis, proposal, approval, verification ... */
  readonly progress: Signal<IncidentProgress>;
  /** Null until the first event is here. */
  readonly status: Signal<IncidentStatus | null>;
  /** The live connection. A replay is `connecting` while its file loads, then `open`, then `closed`. */
  readonly connection: Signal<StreamStatus>;
  /** Why the incident can't be shown, when `connection` is `failed`. */
  readonly problem: Signal<ApiProblem | null>;
  /** Time since the incident opened; it keeps moving between events and stops at the end. */
  readonly elapsedMs: Signal<number>;
  /** The simulated time the incident has reached: when it opened, then when recovery was checked. */
  readonly tick: Signal<number | null>;
  /** The stored record (Live only): who started it and when. Refreshed after a decision. */
  readonly record: Signal<IncidentRecord | null>;
  /** Null in Live mode. */
  readonly replay: ReplayControls | null;
  /** The item exactly as a tool returned it, or null when no tool returned it so far. */
  evidence(id: string): EvidenceItem | null;
  /** Approves the proposal currently shown. Never rejects: failures come back as `problem`. */
  approve(note?: string): Promise<DecisionResult>;
  reject(note?: string): Promise<DecisionResult>;
  /** Tries again after `failed`. */
  retry(): void;
  /** Ends connections and timers. The page that opened the source calls it when it is destroyed. */
  close(): void;
}

/** Opens sources. Call `close()` on what you opened (for example with DestroyRef.onDestroy). */
@Injectable({ providedIn: 'root' })
export class IncidentSources {
  private readonly api = inject(ApiClient);
  private readonly streams = inject(EventStreamService);
  private readonly replays = inject(ReplayService);

  live(incidentId: string): IncidentSource {
    return new LiveIncidentSource(incidentId, this.api, this.streams);
  }

  /** Loads the recording and starts playing it, unless `autoplay` is false. */
  replay(replayId: string, options: { autoplay?: boolean } = {}): IncidentSource {
    return new ReplayIncidentSource(replayId, this.replays, options.autoplay ?? true);
  }
}

const tickOf = (progress: IncidentProgress): number | null =>
  progress.verification?.checked_at_tick ?? progress.context?.tick ?? null;

/** Same rule as the API's incident list: "checkout: error rate high (+1 more)", or the note. */
export function incidentTitle(context: AlertContext | null): string {
  const [first, ...more] = context?.alerts ?? [];
  if (first) {
    return `${first.service}: ${first.rule.replaceAll('_', ' ')}${more.length ? ` (+${more.length} more)` : ''}`;
  }
  const note = context?.note?.trim();
  if (note) return note.length <= 80 ? note : `${note.slice(0, 77)}...`;
  return 'Investigation';
}

function noProposal(): DecisionResult {
  return {
    ok: false,
    problem: new ApiProblem({
      status: 409,
      code: 'wrong_state',
      message: "This incident isn't waiting for a decision.",
    }),
  };
}

const ELAPSED_TICK_MS = 1_000;

export class LiveIncidentSource implements IncidentSource {
  readonly mode = 'live';
  readonly replay = null;

  private readonly stream: EventStream;
  private readonly stored = signal<IncidentRecord | null>(null);
  private readonly clock = signal(Date.now());
  private readonly ticker: ReturnType<typeof setInterval>;

  readonly events: Signal<readonly IncidentEvent[]>;
  readonly connection: Signal<StreamStatus>;
  readonly problem: Signal<ApiProblem | null>;
  readonly record = this.stored.asReadonly();
  readonly progress = computed(() => progressOf(this.events()));
  readonly status = computed(() => this.progress().status);
  readonly title = computed(() => incidentTitle(this.progress().context));
  readonly tick = computed(() => tickOf(this.progress()));
  readonly elapsedMs = computed(() => {
    const { closed, lastAtMs } = this.progress();
    const openedAt = Date.parse(this.stored()?.opened_at ?? '');
    if (closed || Number.isNaN(openedAt)) return lastAtMs;
    return Math.max(lastAtMs, this.clock() - openedAt);
  });
  private readonly items = computed(() => collectEvidence(this.events()));

  constructor(
    readonly id: string,
    private readonly api: ApiClient,
    streams: EventStreamService,
  ) {
    this.stream = streams.open(id);
    this.events = this.stream.events;
    this.connection = this.stream.status;
    this.problem = this.stream.problem;
    this.ticker = setInterval(() => {
      if (!this.progress().closed) this.clock.set(Date.now());
    }, ELAPSED_TICK_MS);
    void this.loadRecord();
  }

  evidence(id: string): EvidenceItem | null {
    return this.items().get(id) ?? null;
  }

  approve(note?: string): Promise<DecisionResult> {
    return this.decide('approved', note);
  }

  reject(note?: string): Promise<DecisionResult> {
    return this.decide('rejected', note);
  }

  retry(): void {
    this.stream.retry();
    void this.loadRecord();
  }

  close(): void {
    clearInterval(this.ticker);
    this.stream.close();
  }

  private async loadRecord(): Promise<void> {
    try {
      this.stored.set(await this.api.incident(this.id));
    } catch {
      // The event stream reports why; without the record only the live elapsed time is missing.
    }
  }

  private async decide(decision: Decision, note?: string): Promise<DecisionResult> {
    const proposal = this.progress().proposal;
    if (!proposal) return noProposal();
    const text = note?.trim();
    const body: DecisionRequest = {
      proposal_sha256: proposal.proposal_sha256,
      ...(text ? { note: text } : {}),
    };
    try {
      const record =
        decision === 'approved'
          ? await this.api.approve(this.id, body)
          : await this.api.reject(this.id, body);
      this.stored.set(record);
      return { ok: true, decision };
    } catch (error) {
      return { ok: false, problem: toProblem(error) };
    }
  }
}

export const REPLAY_REJECTED =
  'You rejected the fix. The recorded run continued with an approval, so the replay ends here.';

export class ReplayIncidentSource implements IncidentSource {
  readonly mode = 'replay';

  private readonly player = signal<ReplayPlayer | null>(null);
  private readonly file = signal<ReplayFile | null>(null);
  private readonly failure = signal<ApiProblem | null>(null);
  private disposed = false;

  readonly problem = this.failure.asReadonly();
  readonly record = signal<IncidentRecord | null>(null).asReadonly();
  readonly title = computed(() => this.file()?.title ?? 'Recorded run');
  readonly events = computed<readonly IncidentEvent[]>(() => this.player()?.events() ?? []);
  readonly progress = computed(() => progressOf(this.events()));
  readonly status = computed(() =>
    this.player()?.rejected() ? 'rejected' : this.progress().status,
  );
  readonly connection = computed<StreamStatus>(() => {
    if (this.failure()) return 'failed';
    const player = this.player();
    if (!player) return 'connecting';
    return player.state() === 'ended' ? 'closed' : 'open';
  });
  readonly tick = computed(() => tickOf(this.progress()));
  readonly elapsedMs = computed(() => this.player()?.positionMs() ?? 0);
  private readonly items = computed(() => collectEvidence(this.events()));

  readonly replay: ReplayControls = {
    file: this.file.asReadonly(),
    state: computed(() => this.player()?.state() ?? 'paused'),
    speed: computed(() => this.player()?.speed() ?? 1),
    shop: computed(() => {
      const file = this.file();
      return (this.progress().verification && file?.state_after) || (file?.state_before ?? null);
    }),
    endNote: computed(() => (this.player()?.rejected() ? REPLAY_REJECTED : null)),
    play: () => this.player()?.play(),
    pause: () => this.player()?.pause(),
    restart: () => this.player()?.restart(),
    setSpeed: (speed) => this.player()?.setSpeed(speed),
  };

  constructor(
    readonly id: string,
    private readonly replays: ReplayService,
    private readonly autoplay: boolean,
  ) {
    void this.load();
  }

  evidence(id: string): EvidenceItem | null {
    const recorded = this.file()?.evidence;
    if (recorded && Object.hasOwn(recorded, id)) return recorded[id] ?? null;
    return this.items().get(id) ?? null;
  }

  approve(): Promise<DecisionResult> {
    return Promise.resolve(
      this.player()?.approve() ? { ok: true, decision: 'approved' } : noProposal(),
    );
  }

  reject(): Promise<DecisionResult> {
    return Promise.resolve(
      this.player()?.reject() ? { ok: true, decision: 'rejected' } : noProposal(),
    );
  }

  retry(): void {
    if (!this.failure()) return;
    this.failure.set(null);
    void this.load();
  }

  close(): void {
    this.disposed = true;
    this.player()?.dispose();
  }

  private async load(): Promise<void> {
    try {
      const file = await this.replays.load(this.id);
      if (this.disposed) return;
      const player = new ReplayPlayer(file.events);
      this.file.set(file);
      this.player.set(player);
      if (this.autoplay) player.play();
    } catch (error) {
      this.failure.set(toProblem(error));
    }
  }
}
