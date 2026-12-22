import type {
  ActionResult,
  AlertContext,
  Approval,
  Diagnosis,
  EventDataMap,
  IncidentEvent,
  IncidentStatus,
  Postmortem,
  ProposedFix,
  StepRecord,
  ValidationReport,
  Verification,
} from './api-types';

/** What is known about an incident after a number of its events. */
export interface IncidentProgress {
  status: IncidentStatus | null;
  context: AlertContext | null;
  /** Finished steps with the time (ms since the incident opened) each one started and finished. */
  steps: readonly LoggedStep[];
  /** The tool call that has started and not finished yet. */
  runningStep: EventDataMap['step.started'] | null;
  validation: ValidationReport | null;
  diagnosis: Diagnosis | null;
  /** Set only when a fix was offered for approval. */
  proposal: { fix: ProposedFix; proposal_sha256: string } | null;
  approval: Approval | null;
  action: ActionResult | null;
  verification: Verification | null;
  postmortem: Postmortem | null;
  /** The safe message of an `error` event. */
  error: string | null;
  closed: boolean;
  lastAtMs: number;
}

export interface LoggedStep {
  record: StepRecord;
  startedAtMs: number;
  finishedAtMs: number;
}

const TERMINAL: readonly IncidentStatus[] = [
  'resolved',
  'unresolved',
  'rejected',
  'no_incident',
  'invalid',
  'error',
];

export function isTerminal(status: IncidentStatus | null): boolean {
  return status !== null && TERMINAL.includes(status);
}

const EMPTY: IncidentProgress = {
  status: null,
  context: null,
  steps: [],
  runningStep: null,
  validation: null,
  diagnosis: null,
  proposal: null,
  approval: null,
  action: null,
  verification: null,
  postmortem: null,
  error: null,
  closed: false,
  lastAtMs: 0,
};

/** Folds events into the current picture, following the status machine in SPEC section 10. */
export function progressOf(events: readonly IncidentEvent[]): IncidentProgress {
  const p: { -readonly [K in keyof IncidentProgress]: IncidentProgress[K] } = { ...EMPTY };
  const steps: LoggedStep[] = [];
  let startedAtMs = 0;
  for (const event of events) {
    p.lastAtMs = Math.max(p.lastAtMs, event.at_ms);
    switch (event.type) {
      case 'incident.opened':
        p.status = 'investigating';
        p.context = event.data.context;
        break;
      case 'step.started':
        p.runningStep = event.data;
        startedAtMs = event.at_ms;
        break;
      case 'step.finished':
        steps.push({
          record: event.data,
          startedAtMs: p.runningStep?.index === event.data.index ? startedAtMs : event.at_ms,
          finishedAtMs: event.at_ms,
        });
        p.runningStep = null;
        break;
      case 'diagnosis.checked':
        p.validation = event.data;
        break;
      case 'diagnosis.ready':
        p.diagnosis = event.data.diagnosis;
        break;
      case 'approval.requested':
        p.status = 'awaiting_approval';
        p.proposal = event.data;
        break;
      case 'approval.decided':
        p.approval = event.data;
        p.status = event.data.decision === 'approved' ? 'fixing' : 'rejected';
        break;
      case 'fix.applied':
        p.action = event.data;
        // A fix that did not run leaves nothing to check; the server calls that unresolved at once.
        p.status = event.data.ok ? 'verifying' : 'unresolved';
        break;
      case 'verification.finished':
        p.verification = event.data;
        p.status = event.data.recovered ? 'resolved' : 'unresolved';
        break;
      case 'postmortem.ready':
        p.postmortem = event.data;
        break;
      case 'error':
        p.error = event.data.message;
        p.runningStep = null;
        break;
      case 'incident.closed':
        p.status = event.data.status;
        p.runningStep = null;
        p.closed = true;
        break;
    }
  }
  p.steps = steps;
  return p;
}
