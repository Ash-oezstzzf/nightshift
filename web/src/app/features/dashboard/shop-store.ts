import {
  DOCUMENT,
  DestroyRef,
  Injectable,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { Router } from '@angular/router';
import { AnnouncerService } from '../../core/announcer.service';
import { ApiClient, toProblem } from '../../core/api-client';
import { type ApiProblem, forbiddenText } from '../../core/api-problem';
import type {
  AuditEntry,
  FaultTypeInfo,
  IncidentStatus,
  IncidentSummary,
  Scenario,
  SimState,
  StartIncidentRequest,
} from '../../core/api-types';
import { AuthService } from '../../core/auth.service';
import { ConnectionService } from '../../core/connection.service';
import { ShiftClockService } from '../../core/shift-clock.service';
import { Loadable } from './loadable';

/** What every loadable can do, whatever it holds. */
type LoadablePart = Pick<Loadable<unknown>, 'settled' | 'load' | 'restart' | 'cancel'>;

/** While one of these is under way the server answers 409 to anything that touches the shop. */
const RUNNING: readonly IncidentStatus[] = ['investigating', 'fixing', 'verifying'];
/** How often to look again while an investigation runs. */
export const REFRESH_MS = 5_000;
const AUDIT_LIMIT = 50;

/** The things a person can do on this page; one at a time. */
export type ShopAction = 'advance' | 'scenario' | 'fault' | 'reset';

/** Everything the dashboard shows, and why its controls may be unavailable. Lives with the page. */
@Injectable()
export class ShopStore {
  private readonly api = inject(ApiClient);
  private readonly auth = inject(AuthService);
  private readonly announcer = inject(AnnouncerService);
  private readonly connection = inject(ConnectionService);
  private readonly document = inject(DOCUMENT);
  private readonly router = inject(Router);

  private readonly clock = inject(ShiftClockService);
  readonly shop = new Loadable<SimState>(
    () => this.api.state(),
    (state) => this.clock.set(state.tick),
  );
  readonly incidents = new Loadable<IncidentSummary[]>(() => this.api.incidents());
  readonly scenarios = new Loadable<Scenario[]>(() => this.api.scenarios());
  readonly faultTypes = new Loadable<FaultTypeInfo[]>(() => this.api.faultTypes());
  readonly audit = new Loadable<AuditEntry[]>(() => this.api.audit(AUDIT_LIMIT));

  readonly canOperate = computed(() => this.auth.can('operator'));
  readonly canAudit = computed(() => this.auth.can('approver'));

  /** Everything this role loads has been answered once, so the page can appear in one piece. */
  readonly ready = computed(() => this.needed().every((part) => part.settled()));

  /** The incident under way, if there is one. */
  readonly running = computed(
    () => this.incidents.value()?.find((incident) => RUNNING.includes(incident.status)) ?? null,
  );
  /** The alert ID, or 'note', of the investigation being started. */
  readonly starting = signal<string | null>(null);
  readonly changing = signal<ShopAction | null>(null);

  /** Why nobody can touch the shop right now, or null. */
  readonly blocked = computed(() => {
    if (this.connection.offline()) return "The server can't be reached.";
    if (this.connection.notReady()) return 'The server failed one of its checks.';
    if (this.running()) return 'An investigation is already running. Wait for it to finish.';
    return null;
  });
  /** Why this person can't start an investigation right now, or null. */
  readonly investigateBlocked = computed(
    () =>
      this.roleText('start investigations') ??
      this.blocked() ??
      (this.connection.modelMissing()
        ? "Investigations need the model, and it isn't available."
        : null),
  );

  constructor() {
    void this.loadAll();
    const destroyRef = inject(DestroyRef);
    destroyRef.onDestroy(() => this.all().forEach((part) => part.cancel()));

    let wasOffline = false;
    effect(() => {
      const server = this.connection.server();
      if (server === 'online' && wasOffline) untracked(() => void this.loadAll());
      if (server !== 'unknown') wasOffline = server === 'offline';
    });

    const isRunning = computed(() => this.running() !== null);
    effect((onCleanup) => {
      if (!isRunning()) return;
      const timer = setInterval(() => {
        if (!this.document.hidden) void this.refresh();
      }, REFRESH_MS);
      onCleanup(() => clearInterval(timer));
    });
  }

  /** "Your role (viewer) can't ...", or null when an operator is signed in. */
  roleText(what: string): string | null {
    const role = this.auth.role();
    return role === null || this.canOperate() ? null : forbiddenText(role, what, 'operator');
  }

  async loadAll(): Promise<void> {
    await Promise.all(this.needed().map((part) => part.load()));
  }

  /** "Try again" for the whole page. */
  async restart(): Promise<void> {
    await Promise.all(this.needed().map((part) => part.restart()));
  }

  /** The parts that change by themselves or after an action. */
  async refresh(): Promise<void> {
    await Promise.all([this.shop.load(), this.incidents.load(), this.refreshAudit()]);
  }

  /** Changes the shop. Resolves to the problem, or null when it worked. */
  async change(
    action: ShopAction,
    request: () => Promise<SimState>,
    done: (state: SimState) => string,
  ): Promise<ApiProblem | null> {
    this.changing.set(action);
    try {
      const state = await request();
      this.shop.set(state);
      this.announcer.announce(done(state));
      return null;
    } catch (error) {
      return this.explain(toProblem(error));
    } finally {
      this.changing.set(null);
      void this.refreshAudit();
    }
  }

  /** Starts an investigation and opens it. Resolves to the problem, or null when it worked. */
  async investigate(body: StartIncidentRequest): Promise<ApiProblem | null> {
    this.starting.set(body.alert_id ?? 'note');
    try {
      const { incident_id } = await this.api.startIncident(body);
      await this.router.navigate(['/incidents', incident_id]);
      return null;
    } catch (error) {
      return this.explain(toProblem(error));
    } finally {
      this.starting.set(null);
    }
  }

  /** Brings the page in line with what the refusal says about the server. */
  private explain(problem: ApiProblem): ApiProblem {
    if (problem.code === 'busy') void this.incidents.load();
    if (problem.code === 'model_unavailable') void this.connection.checkNow();
    if (problem.code === 'not_found' || problem.code === 'wrong_state') void this.shop.load();
    return problem;
  }

  private refreshAudit(): Promise<void> {
    return this.canAudit() ? this.audit.load() : Promise.resolve();
  }

  private needed(): LoadablePart[] {
    return [
      this.shop,
      this.incidents,
      this.scenarios,
      ...(this.canOperate() ? [this.faultTypes] : []),
      ...(this.canAudit() ? [this.audit] : []),
    ];
  }

  private all(): LoadablePart[] {
    return [this.shop, this.incidents, this.scenarios, this.faultTypes, this.audit];
  }
}
