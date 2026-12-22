/** Builds the scripted event stream of one incident, with the bookkeeping the server would do. */
import type {
  Alert,
  Diagnosis,
  EventDataMap,
  EventType,
  EvidenceItem,
  IncidentEvent,
  IncidentRecord,
  IncidentStatus,
  IncidentSummary,
  Postmortem,
  ReplayFile,
  SimState,
  StepRecord,
  TimelineEntry,
  ToolResult,
  ValidationReport,
  Verification,
} from '../../app/core/api-types';
import { collectEvidence } from '../../app/core/evidence';
import { progressOf } from '../../app/core/incident-progress';
import { tickToClock } from '../../app/core/time';

export interface IncidentScript {
  /** Which outcome this is, for example "resolved" or "injection". */
  key: string;
  id: string;
  title: string;
  description: string;
  openedTick: number;
  openedAt: string;
  scenarioId: string | null;
  /** The whole run. Where a person decides, they approve; see {@link rejectionEvents}. */
  events: readonly IncidentEvent[];
  evidence: Readonly<Record<string, EvidenceItem>>;
  stateBefore: SimState;
  stateAfter: SimState | null;
}

export interface ScriptHead {
  key: string;
  id: string;
  title: string;
  description: string;
  openedAt: string;
  before: SimState;
  after?: SimState | null;
  /** What a person reported, when no alert is firing. */
  note?: string;
}

export interface StepSpec {
  kind?: StepRecord['kind'];
  tool: string | null;
  args?: Record<string, unknown>;
  reason?: string;
  items?: readonly object[];
  /** Extra envelope fields, such as the log patterns. */
  extra?: Record<string, unknown>;
  error?: string;
  flags?: string[];
  modelMs?: number;
  toolMs?: number;
}

export type NarrativeSpec = Omit<Postmortem, 'timeline' | 'markdown' | 'written_by'> & {
  written_by?: Postmortem['written_by'];
};

const CHECKED_OK: ValidationReport = {
  ok: true,
  retried: false,
  errors_first: [],
  errors_retry: [],
  invalid_evidence_first: [],
};

/** 64 hex digits that depend on the text. Not the server's SHA-256: the UI treats it as opaque. */
function fakeHash(text: string): string {
  let out = '';
  for (let round = 0; out.length < 64; round++) {
    let hash = 2166136261 ^ round;
    for (const char of text) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
    out += (hash >>> 0).toString(16).padStart(8, '0');
  }
  return out;
}

export class ScriptBuilder {
  private readonly events: IncidentEvent[] = [];
  private readonly head: ScriptHead;
  private at = 0;
  private steps = 0;
  private diagnosis: Diagnosis | null = null;
  private proposal = '';
  private readonly timeline: TimelineEntry[] = [];

  constructor(head: ScriptHead) {
    this.head = head;
    const { tick, clock, alerts } = head.before;
    const reported = head.note ?? null;
    this.emit(0, 'incident.opened', {
      context: { tick, clock, alerts: reported ? [] : alerts, note: reported },
    });
    for (const change of head.before.recent_changes.toReversed()) {
      this.note(change.tick, change.summary, [change.id]);
    }
    for (const alert of reported ? [] : alerts) {
      this.note(alert.started_tick, `Alert: ${alert.summary}`, [alert.id]);
    }
    this.note(tick, 'Investigation started', []);
  }

  step(spec: StepSpec): this {
    const kind = spec.kind ?? 'tool_call';
    const modelMs = spec.modelMs ?? 4200 + ((this.steps * 1370) % 2600);
    const toolMs = kind === 'tool_call' ? (spec.toolMs ?? 6 + ((this.steps * 7) % 20)) : 0;
    const index = this.steps++;
    const args = spec.args ?? {};
    const reason = spec.reason ?? '';
    const result: ToolResult | null =
      kind === 'tool_call'
        ? {
            tool: spec.tool ?? '',
            as_of_tick: this.head.before.tick,
            items: (spec.items ?? []).map((item) => ({ ...item })),
            truncated: false,
            note: null,
            ...spec.extra,
          }
        : null;
    const record: StepRecord = {
      index,
      kind,
      tool: spec.tool,
      arguments: args,
      reason,
      ok: spec.error === undefined,
      error: spec.error ?? null,
      evidence_ids: [],
      result_preview: result ? JSON.stringify(result).slice(0, 600) : '',
      result,
      flags: spec.flags ?? [],
      model_ms: modelMs,
      tool_ms: toolMs,
      prompt_tokens: 2100 + index * 540,
      completion_tokens: 32 + ((index * 11) % 30),
    };
    this.emit(modelMs, 'step.started', { index, tool: spec.tool, arguments: args, reason });
    // The IDs of the result, found the way the server finds them.
    const probe = event(this.head.id, 'step.finished', 0, 0, record);
    record.evidence_ids = [...collectEvidence([probe]).keys()].sort();
    this.emit(toolMs, 'step.finished', record);
    return this;
  }

  final(reason: string): this {
    return this.step({ kind: 'final', tool: 'final_answer', reason });
  }

  /** The agent's answer passed the checks (perhaps on the second try). */
  diagnose(diagnosis: Diagnosis, checked: Partial<ValidationReport> = {}): this {
    this.diagnosis = diagnosis;
    this.emit(checked.retried ? 19_400 : 9_800, 'diagnosis.checked', { ...CHECKED_OK, ...checked });
    const incident = diagnosis.status === 'incident' && diagnosis.proposed_fix.action !== 'none';
    const fix = diagnosis.proposed_fix;
    this.proposal = incident ? fakeHash(JSON.stringify(fix)) : '';
    this.emit(4, 'diagnosis.ready', {
      status: incident ? 'awaiting_approval' : 'no_incident',
      diagnosis,
      proposal_sha256: incident ? this.proposal : null,
    });
    this.note(
      this.head.before.tick,
      `Diagnosis: ${diagnosis.root_cause.service} ${diagnosis.root_cause.category.replaceAll('_', ' ')}`,
      diagnosis.evidence,
    );
    if (incident) {
      this.emit(1, 'approval.requested', { fix, proposal_sha256: this.proposal });
      return this;
    }
    return this.close('no_incident');
  }

  /** The answer failed the checks twice, so no fix is offered. */
  invalid(first: string[], retry: string[], madeUp: string[]): this {
    this.emit(21_300, 'diagnosis.checked', {
      ok: false,
      retried: true,
      errors_first: first,
      errors_retry: retry,
      invalid_evidence_first: madeUp,
    });
    this.emit(3, 'diagnosis.ready', { status: 'invalid', diagnosis: null, proposal_sha256: null });
    return this.close('invalid');
  }

  fail(message: string): this {
    this.emit(30_000, 'error', { message });
    return this.close('error');
  }

  /** A person approves; the fix runs, is checked, and the postmortem is written. */
  approve(options: {
    change: { id: string; message: string };
    verification: Verification;
    narrative: NarrativeSpec;
  }): this {
    const { tick } = this.head.before;
    const fix = this.diagnosis?.proposed_fix;
    if (!fix) throw new Error('diagnose() comes first');
    this.emit(6_500, 'approval.decided', {
      decision: 'approved',
      by: 'replay-recorder',
      role: 'approver',
      note: 'Recorded run: the replay recorder approved the proposed fix.',
      tick,
      at: new Date(Date.parse(this.head.openedAt) + this.at).toISOString(),
      proposal_sha256: this.proposal,
    });
    this.note(tick, `Approved by replay-recorder: ${fix.action} on ${fix.target}`, []);
    this.emit(420, 'fix.applied', {
      ok: true,
      action: fix.action,
      target: fix.target,
      params: fix.params,
      change_id: options.change.id,
      message: options.change.message,
      tick,
    });
    this.note(tick, options.change.message, [options.change.id]);
    const { verification } = options;
    this.emit(1_800, 'verification.finished', verification);
    this.note(
      verification.checked_at_tick,
      verification.recovered ? 'Recovery check passed' : 'Recovery check failed',
      verification.checks.map((check) => check.evidence_id),
    );
    const postmortem: Postmortem = {
      written_by: 'model',
      ...options.narrative,
      timeline: this.timeline,
      markdown: '',
    };
    postmortem.markdown = markdown(postmortem);
    this.emit(14_600, 'postmortem.ready', postmortem);
    return this.close(verification.recovered ? 'resolved' : 'unresolved');
  }

  build(): IncidentScript {
    const { key, id, title, description, openedAt, before, after } = this.head;
    return {
      key,
      id,
      title,
      description,
      openedAt,
      openedTick: before.tick,
      scenarioId: before.scenario_id,
      events: this.events,
      evidence: Object.fromEntries(collectEvidence(this.events)),
      stateBefore: before,
      stateAfter: after ?? null,
    };
  }

  private close(status: IncidentStatus): this {
    this.emit(2, 'incident.closed', { status });
    return this;
  }

  private note(tick: number, what: string, evidence: string[]): void {
    this.timeline.push({ tick, clock: tickToClock(tick), event: what, evidence });
  }

  private emit<K extends EventType>(afterMs: number, type: K, data: EventDataMap[K]): void {
    this.at = Math.round((this.at + afterMs) * 10) / 10;
    this.events.push(event(this.head.id, type, this.events.length, this.at, data));
  }
}

function event<K extends EventType>(
  incidentId: string,
  type: K,
  seq: number,
  atMs: number,
  data: EventDataMap[K],
): IncidentEvent {
  // The pairing of `type` and `data` is checked by the parameters; TypeScript can't see it in the union.
  return { type, incident_id: incidentId, seq, at_ms: atMs, data } as IncidentEvent;
}

function markdown(pm: Postmortem): string {
  const rows = pm.timeline.map((entry) => `- ${entry.clock} ${entry.event}`);
  return [
    `# ${pm.title}`,
    pm.summary,
    '## Timeline',
    rows.join('\n'),
    '## Impact',
    pm.impact,
    '## Root cause',
    pm.root_cause,
    '## Fix',
    pm.fix,
    '## Follow-ups',
    pm.follow_ups.map((item) => `- ${item}`).join('\n'),
  ].join('\n\n');
}

// ---- Views on a script -----------------------------------------------------------------------------

export function firstOf<K extends EventType>(
  script: IncidentScript,
  type: K,
): Extract<IncidentEvent, { type: K }> | null {
  const found = script.events.find((e) => e.type === type);
  return (found as Extract<IncidentEvent, { type: K }> | undefined) ?? null;
}

/** The events up to and including the first one of `type` (all of them when there is none). */
export function eventsUntil(script: IncidentScript, type: EventType): readonly IncidentEvent[] {
  const index = script.events.findIndex((e) => e.type === type);
  return index < 0 ? script.events : script.events.slice(0, index + 1);
}

/** The run with a rejection instead of the approval: nothing is applied and it closes. */
export function rejectionEvents(
  script: IncidentScript,
  by = 'ash',
  note: string | null = null,
): readonly IncidentEvent[] {
  const before = eventsUntil(script, 'approval.requested');
  const request = before.at(-1);
  if (request?.type !== 'approval.requested') throw new Error(`${script.key} asks for no approval`);
  const at = request.at_ms + 8_000;
  return [
    ...before,
    event(script.id, 'approval.decided', request.seq + 1, at, {
      decision: 'rejected',
      by,
      role: 'approver',
      note,
      tick: script.openedTick,
      at: new Date(Date.parse(script.openedAt) + at).toISOString(),
      proposal_sha256: request.data.proposal_sha256,
    }),
    event(script.id, 'incident.closed', request.seq + 2, at + 2, { status: 'rejected' }),
  ];
}

/** GET /incidents/{id} after these events. */
export function recordOf(
  script: IncidentScript,
  events: readonly IncidentEvent[] = script.events,
): IncidentRecord {
  const progress = progressOf(events);
  const context = progress.context ?? {
    tick: script.openedTick,
    clock: '',
    alerts: [],
    note: null,
  };
  const steps = progress.steps.map((step) => step.record);
  const sum = (pick: (step: StepRecord) => number): number =>
    steps.reduce((total, step) => total + pick(step), 0);
  const finished = events.some((e) => e.type === 'diagnosis.ready' || e.type === 'error');
  return {
    id: script.id,
    status: progress.status ?? 'investigating',
    opened_tick: script.openedTick,
    opened_at: script.openedAt,
    started_by: 'omar',
    scenario_id: script.scenarioId,
    proposal_sha256: progress.proposal?.proposal_sha256 ?? null,
    context,
    investigation: finished
      ? {
          status: progress.error ? 'error' : progress.diagnosis ? 'diagnosed' : 'invalid',
          diagnosis: progress.diagnosis,
          first_answer: null,
          validation: progress.validation ?? { ...CHECKED_OK, ok: false },
          steps,
          returned_ids: [...new Set(steps.flatMap((step) => step.evidence_ids))].sort(),
          tool_calls: steps.filter((step) => step.kind === 'tool_call').length,
          model_calls: steps.length + 1,
          prompt_tokens: sum((step) => step.prompt_tokens),
          completion_tokens: sum((step) => step.completion_tokens),
          wall_ms: progress.lastAtMs,
          model: 'qwen3:4b',
          think: false,
          step_mode: 'schema',
          stopped_by: progress.error ? 'error' : 'answer',
          error: progress.error,
        }
      : null,
    diagnosis: progress.diagnosis,
    approval: progress.approval,
    action: progress.action,
    verification: progress.verification,
    postmortem: progress.postmortem,
  };
}

/** The entry of GET /incidents, with the title the server gives it. */
export function summaryOf(record: IncidentRecord): IncidentSummary {
  const [first, ...more]: Alert[] = record.context.alerts;
  const suffix = more.length > 0 ? ` (+${more.length} more)` : '';
  return {
    id: record.id,
    status: record.status,
    opened_tick: record.opened_tick,
    opened_at: record.opened_at,
    title: first
      ? `${first.service}: ${first.rule.replaceAll('_', ' ')}${suffix}`
      : (record.context.note ?? 'Investigation').slice(0, 80),
  };
}

/** A replay file made from a script and marked as a sample. */
export function replayOf(script: IncidentScript, id: string): ReplayFile {
  return {
    format: 'nightshift-replay/1',
    id,
    title: script.title,
    description: script.description,
    recorded_at: '2026-12-17',
    model: 'qwen3:4b',
    think: false,
    step_mode: 'schema',
    scenario_id: script.scenarioId,
    outcome: progressOf(script.events).status ?? 'error',
    sample: true,
    state_before: script.stateBefore,
    state_after: script.stateAfter,
    events: [...script.events],
    evidence: { ...script.evidence },
  };
}
