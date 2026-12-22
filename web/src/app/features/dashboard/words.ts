import type {
  Alert,
  ChangeKind,
  IncidentSummary,
  MetricName,
  ServiceKind,
  ServiceState,
  SimState,
} from '../../core/api-types';
import { plural } from '../../core/api-problem';
import { formatDate } from '../../core/time';
import { formatMetric } from '../../shared/labels';

export const KIND_LABELS: Readonly<Record<ServiceKind, string>> = {
  frontend: 'Front end',
  gateway: 'Gateway',
  service: 'Service',
  worker: 'Worker',
  queue: 'Queue',
  database: 'Database',
  cache: 'Cache',
  external: 'External',
};

export const CHANGE_LABELS: Readonly<Record<ChangeKind, string>> = {
  deploy: 'Deploy',
  rollback: 'Rollback',
  flag: 'Flag change',
  config: 'Config change',
  restart: 'Restart',
  scale: 'Scaling',
};

/** Charted metrics in the order a tile shows them, with names short enough for it. */
export const TILE_METRICS: readonly { metric: MetricName; label: string }[] = [
  { metric: 'error_rate', label: 'Errors' },
  { metric: 'p99_ms', label: 'p99' },
  { metric: 'rps', label: 'Req/s' },
  { metric: 'queue_depth', label: 'Depth' },
];

/** The tile's label already says "Req/s", so its value does not. */
export function tileValue(metric: MetricName, value: number | undefined): string {
  return value === undefined ? 'No data' : formatMetric(metric, value).replace(' req/s', '');
}

/** The alert rules with one threshold for every service (SPEC section 4). */
const FIXED_THRESHOLDS: Partial<Record<MetricName, number>> = {
  error_rate: 0.05,
  pool_util: 0.9,
  queue_depth: 500,
};

/**
 * Where a metric of a service becomes a problem. The latency threshold depends on the service's normal
 * latency, which only its firing alert tells.
 */
export function thresholdOf(
  metric: MetricName,
  service: string,
  alerts: readonly Alert[],
): number | null {
  if (metric === 'p99_ms') {
    const alert = alerts.find((a) => a.service === service && a.rule === 'latency_high');
    return alert?.threshold ?? null;
  }
  return FIXED_THRESHOLDS[metric] ?? null;
}

export function isSerious(service: ServiceState, alerts: readonly Alert[]): boolean {
  return (
    service.status === 'down' ||
    alerts.some((alert) => alert.service === service.name && alert.severity === 'critical')
  );
}

export function alertCount(state: SimState): string {
  const n = state.alerts.length;
  return n === 0
    ? 'No alerts are firing.'
    : `${plural(n, 'alert')} ${n === 1 ? 'is' : 'are'} firing.`;
}

/** "1 of 12 services needs attention." */
export function healthSummary(state: SimState): string {
  const total = state.services.length;
  const bad = state.services.filter((service) => service.status !== 'healthy').length;
  if (bad === 0) return `All ${total} services are healthy.`;
  return `${bad} of ${total} services ${bad === 1 ? 'needs' : 'need'} attention.`;
}

export function awaitingApproval(incidents: readonly IncidentSummary[] | null): boolean {
  return (incidents ?? []).some((incident) => incident.status === 'awaiting_approval');
}

const two = (n: number): string => String(n).padStart(2, '0');

/** A real moment in the person's own time zone: "17 Dec 2026, 21:04". */
export function formatMoment(iso: string, seconds = false): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const day = `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
  const time = `${two(date.getHours())}:${two(date.getMinutes())}`;
  return `${formatDate(day)}, ${time}${seconds ? `:${two(date.getSeconds())}` : ''}`;
}

/** "error_rate" as a field label: "Error rate". */
export function humanize(name: string): string {
  const words = name.replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}
