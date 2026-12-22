import type { EvidenceItem, IncidentEvent } from './api-types';

/** The evidence ID grammar of SPEC section 6 (`contracts.EVIDENCE_PATTERNS`). */
export type EvidenceKind =
  | 'service'
  | 'dep'
  | 'alert'
  | 'metric'
  | 'log'
  | 'trace'
  | 'deploy'
  | 'rollback'
  | 'flag'
  | 'config'
  | 'restart'
  | 'scale'
  | 'runbook'
  | 'incident';

const PATTERNS: readonly (readonly [EvidenceKind, RegExp])[] = [
  ['service', /^service:[a-z][a-z0-9-]*$/],
  ['dep', /^dep:[a-z][a-z0-9-]*->[a-z][a-z0-9-]*$/],
  ['alert', /^alert:[a-z][a-z0-9-]*:[a-z_]+:t\d+$/],
  ['metric', /^metric:[a-z][a-z0-9-]*:[a-z0-9_]+:t\d+-\d+$/],
  ['log', /^log:[a-z][a-z0-9-]*:t\d+:\d+$/],
  ['trace', /^trace:t\d+:\d+$/],
  ['deploy', /^change:deploy:[a-z][a-z0-9-]*:v\d+\.\d+\.\d+$/],
  ['rollback', /^change:rollback:[a-z][a-z0-9-]*:v\d+\.\d+\.\d+:t\d+$/],
  ['flag', /^change:flag:[a-z0-9_]+:t\d+$/],
  ['config', /^change:config:[a-z][a-z0-9-]*:[a-z0-9_.]+:t\d+$/],
  ['restart', /^change:restart:[a-z][a-z0-9-]*:t\d+$/],
  ['scale', /^change:scale:[a-z][a-z0-9-]*:t\d+$/],
  ['runbook', /^runbook:[a-z0-9-]+#[a-z0-9-]+$/],
  ['incident', /^incident:[a-z0-9-]+$/],
];

export function evidenceKind(id: string): EvidenceKind | null {
  return PATTERNS.find(([, pattern]) => pattern.test(id))?.[0] ?? null;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Every item the tools returned in these events, by evidence ID and exactly as returned. A log line
 * known only as the example of a pattern maps to that pattern, because it can be cited too. Same
 * rules as `nightshift.replay.collect_evidence`, so Live and Replay show the same item for an ID.
 */
export function collectEvidence(
  events: readonly IncidentEvent[],
): ReadonlyMap<string, EvidenceItem> {
  const found = new Map<string, EvidenceItem>();
  const examples = new Map<string, EvidenceItem>();

  const walk = (value: unknown): void => {
    if (Array.isArray(value)) {
      value.forEach(walk);
    } else if (isObject(value)) {
      const id = value['id'];
      const example = value['example_id'];
      if (typeof id === 'string' && evidenceKind(id) && !found.has(id)) found.set(id, value);
      if (typeof example === 'string' && evidenceKind(example) && !examples.has(example)) {
        examples.set(example, value);
      }
      Object.values(value).forEach(walk);
    }
  };

  for (const event of events) {
    if (event.type === 'step.finished') walk(event.data.result);
  }
  return new Map([...examples, ...found]);
}
