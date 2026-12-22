import type { IncidentStatus } from '../../core/api-types';
import type { IncidentSource } from '../../core/incident-source';
import type { StreamStatus } from '../../core/event-stream.service';
import { STATUS_LOOK, categoryLabel } from '../../shared/labels';
import { plural } from '../../core/api-problem';
import { resultSummary, validationSummary } from './words';

/** What a listener has already been told. */
export interface Heard {
  steps: number;
  status: IncidentStatus | null;
  diagnosis: boolean;
  postmortem: boolean;
  connection: StreamStatus;
}

export function heardSoFar(source: IncidentSource): Heard {
  const progress = source.progress();
  return {
    steps: progress.steps.length,
    status: source.status(),
    diagnosis: progress.diagnosis !== null || progress.validation?.ok === false,
    postmortem: progress.postmortem !== null,
    connection: source.connection(),
  };
}

/** More new steps than this are counted, not read out. */
const MAX_READ = 2;

/** What to announce since `before`; null before anything was said. */
export function newsSince(before: Heard | null, source: IncidentSource): string {
  const now = heardSoFar(source);
  const progress = source.progress();
  const status = now.status ? `${STATUS_LOOK[now.status].label}.` : '';
  if (!before || now.steps < before.steps) {
    return `${status} ${plural(now.steps, 'step')} in the watch log.`.trim();
  }
  const news: string[] = [];
  if (now.connection === 'reconnecting' && before.connection !== 'reconnecting') {
    news.push('Connection lost. Reconnecting.');
  } else if (before.connection === 'reconnecting' && now.connection === 'open') {
    news.push('Connected again.');
  }
  const steps = progress.steps.slice(before.steps);
  if (steps.length > MAX_READ) {
    news.push(`${steps.length} new steps, up to step ${now.steps}.`);
  } else {
    for (const { record } of steps) {
      const what =
        record.kind === 'invalid'
          ? 'invalid call'
          : record.kind === 'duplicate'
            ? 'repeated call, not run again'
            : record.kind === 'final'
              ? 'ready to answer'
              : (resultSummary(record) ?? 'the tool failed');
      const tool = record.kind === 'final' || !record.tool ? '' : `${record.tool}, `;
      const flag = record.flags.includes('possible_injection') ? ' Possible prompt injection.' : '';
      news.push(`Step ${record.index + 1}: ${tool}${what}.${flag}`);
    }
  }
  if (now.diagnosis && !before.diagnosis) {
    const { diagnosis, validation } = progress;
    if (diagnosis?.status === 'incident') {
      const { service, category } = diagnosis.root_cause;
      news.push(`Diagnosis: ${service}, ${categoryLabel(category)}.`);
    } else if (validation && !validation.ok) {
      news.push(validationSummary(validation));
    }
  }
  if (now.status !== before.status && status) news.push(status);
  if (now.postmortem && !before.postmortem) news.push('The postmortem is ready.');
  return news.join(' ');
}
