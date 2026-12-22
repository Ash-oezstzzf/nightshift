import type { EventType, IncidentEvent } from './api-types';

/** Every event type, for `addEventListener` and for checking what arrives. */
export const EVENT_TYPES: readonly EventType[] = [
  'incident.opened',
  'step.started',
  'step.finished',
  'diagnosis.checked',
  'diagnosis.ready',
  'approval.requested',
  'approval.decided',
  'fix.applied',
  'verification.finished',
  'postmortem.ready',
  'incident.closed',
  'error',
];

/** Checks the envelope. The data inside comes from our own server or a replay file we ship. */
export function isIncidentEvent(value: unknown): value is IncidentEvent {
  if (typeof value !== 'object' || value === null) return false;
  const event = value as Record<string, unknown>;
  return (
    typeof event['type'] === 'string' &&
    (EVENT_TYPES as readonly string[]).includes(event['type']) &&
    Number.isInteger(event['seq']) &&
    typeof event['at_ms'] === 'number' &&
    typeof event['data'] === 'object' &&
    event['data'] !== null
  );
}

export function parseEvent(text: string): IncidentEvent | null {
  try {
    const value: unknown = JSON.parse(text);
    return isIncidentEvent(value) ? value : null;
  } catch {
    return null;
  }
}
