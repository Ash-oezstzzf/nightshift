import type { Alert, EventType, IncidentEvent, StepRecord } from '../../core/api-types';
import type { IncidentSource } from '../../core/incident-source';
import type { IconName } from '../../shared/icon';
import { STATUS_LOOK, type Tone, fixDone } from '../../shared/labels';
import { tickToClock } from '../../core/time';
import { asSentence, validationSummary } from './words';

/** A step of the agent. The same entry first shows the running call, then its result. */
export interface StepEntry {
  type: 'step';
  key: string;
  atMs: number;
  /** 1, 2, 3 ... */
  number: number;
  tool: string | null;
  arguments: Readonly<Record<string, unknown>>;
  reason: string;
  /** Null while the tool runs. */
  record: StepRecord | null;
}

/** Everything else that happens in an incident. */
export interface EventEntry {
  type: 'event';
  key: string;
  atMs: number;
  icon: IconName;
  tone: Tone;
  title: string;
  lines: readonly string[];
  alerts?: readonly Alert[];
  /** Words a person typed. */
  quote?: string | null;
  /** The person has to decide now: offer the way to the decision. */
  waiting?: boolean;
}

export type LogEntry = StepEntry | EventEntry;

/** The watch log: the incident's events as entries, oldest first. */
export function logEntries(source: IncidentSource): readonly LogEntry[] {
  const entries: LogEntry[] = [];
  const progress = source.progress();
  const finished = new Map(progress.steps.map((step) => [step.record.index, step.record]));
  const stepsSeen = new Set<number>();
  const waiting = source.status() === 'awaiting_approval';

  const step = (event: IncidentEvent & { type: 'step.started' | 'step.finished' }): void => {
    const { index } = event.data;
    if (stepsSeen.has(index)) return;
    stepsSeen.add(index);
    const record = finished.get(index) ?? null;
    // The server drops empty arguments when it runs the call, so the record is the truth.
    const shown = record ?? event.data;
    entries.push({
      type: 'step',
      key: `step-${index}`,
      atMs: event.at_ms,
      number: index + 1,
      tool: shown.tool,
      arguments: shown.arguments,
      reason: shown.reason,
      record,
    });
  };
  const add = (
    event: { type: EventType; at_ms: number },
    entry: Omit<EventEntry, 'type' | 'key' | 'atMs'>,
  ): void => {
    entries.push({ type: 'event', key: event.type, atMs: event.at_ms, ...entry });
  };

  for (const event of source.events()) {
    switch (event.type) {
      case 'incident.opened': {
        const { alerts, note, clock } = event.data.context;
        add(event, {
          icon: 'alert',
          tone: 'active',
          title: alerts.length > 0 ? 'Investigation opened' : 'Investigation opened from a report',
          lines: [`It was ${clock} in the shop.`],
          alerts,
          quote: note,
        });
        break;
      }
      case 'step.started':
      case 'step.finished':
        step(event);
        break;
      case 'diagnosis.checked':
        add(event, {
          icon: event.data.ok ? 'ok' : 'bad',
          tone: event.data.ok ? 'ok' : 'bad',
          title: 'Answer checked',
          lines: [validationSummary(event.data)],
        });
        break;
      case 'approval.requested':
        add(event, {
          icon: 'warn',
          tone: 'warn',
          title: 'Fix proposed',
          lines: [
            waiting
              ? 'Nothing runs until an approver decides.'
              : 'The run stopped here until an approver decided.',
          ],
          waiting,
        });
        break;
      case 'approval.decided': {
        const { decision, by, note, tick } = event.data;
        const fix = progress.proposal?.fix;
        add(event, {
          icon: decision === 'approved' ? 'ok' : 'unknown',
          tone: decision === 'approved' ? 'ok' : 'unknown',
          title: fix ? fixDone(fix, decision) : `Fix ${decision}`,
          lines: [`Decided by ${by} at ${tickToClock(tick)}.`],
          quote: note,
        });
        break;
      }
      case 'fix.applied':
        add(event, {
          icon: event.data.ok ? 'ok' : 'bad',
          tone: event.data.ok ? 'ok' : 'bad',
          title: event.data.ok ? 'Fix applied' : "The fix didn't run",
          lines: [asSentence(event.data.message)],
        });
        break;
      case 'verification.finished':
        add(event, {
          icon: event.data.recovered ? 'ok' : 'bad',
          tone: event.data.recovered ? 'ok' : 'bad',
          title: event.data.recovered ? 'The shop recovered' : "The shop didn't recover",
          lines: [`Checked at ${tickToClock(event.data.checked_at_tick)}.`],
        });
        break;
      case 'postmortem.ready':
        add(event, { icon: 'log', tone: 'unknown', title: 'Postmortem ready', lines: [] });
        break;
      case 'error':
        add(event, {
          icon: 'bad',
          tone: 'bad',
          title: 'The run stopped',
          lines: [event.data.message],
        });
        break;
      case 'incident.closed': {
        const look = STATUS_LOOK[event.data.status];
        add(event, {
          icon: look.icon,
          tone: look.tone,
          title: 'Incident closed',
          lines: [`Status: ${look.label}.`],
        });
        break;
      }
      case 'diagnosis.ready':
        break; // the diagnosis has its own panel
    }
  }
  const endNote = source.replay?.endNote();
  if (endNote) {
    entries.push({
      type: 'event',
      key: 'end-note',
      atMs: source.elapsedMs(),
      icon: 'unknown',
      tone: 'unknown',
      title: progress.proposal ? fixDone(progress.proposal.fix, 'rejected') : 'Fix rejected',
      lines: [endNote],
    });
  }
  return entries;
}

/** What is happening right now, for the last line of the log. Null when nothing is. */
export function currentActivity(source: IncidentSource): string | null {
  const { closed, runningStep, steps, validation, verification, action, postmortem, error } =
    source.progress();
  const status = source.status();
  if (closed || error !== null || source.replay?.endNote()) return null;
  if (source.connection() === 'reconnecting') {
    return 'Connection lost. Reconnecting. New entries appear when it is back.';
  }
  if (source.connection() !== 'open') return null;
  if (status === 'awaiting_approval') return null;
  if (status === 'fixing') return 'Applying the fix...';
  if (status === 'verifying') return 'Checking whether the shop recovered...';
  if (postmortem) return null;
  if (verification || action) return 'Writing the postmortem...';
  if (runningStep) return null; // its own entry says so
  if (validation) return 'Preparing the diagnosis...';
  return steps.at(-1)?.record.kind === 'final'
    ? 'Writing the diagnosis...'
    : 'Choosing the next step...';
}
