import type {
  AlertSeverity,
  Category,
  HealthStatus,
  IncidentStatus,
  MetricName,
  ProposedFix,
  ServiceKind,
} from '../core/api-types';
import type { EvidenceKind } from '../core/evidence';
import type { IconName } from './icon';

export type Tone = 'ok' | 'warn' | 'bad' | 'unknown' | 'active';
export type AnyStatus = HealthStatus | IncidentStatus | AlertSeverity;

export interface StatusLook {
  label: string;
  icon: IconName;
  tone: Tone;
}

/** The exact words, icons and colour families of the design system's status tables. */
export const STATUS_LOOK: Readonly<Record<AnyStatus, StatusLook>> = {
  healthy: { label: 'Healthy', icon: 'ok', tone: 'ok' },
  degraded: { label: 'Degraded', icon: 'warn', tone: 'warn' },
  down: { label: 'Down', icon: 'bad', tone: 'bad' },
  unknown: { label: 'Unknown', icon: 'unknown', tone: 'unknown' },
  investigating: { label: 'Investigating', icon: 'progress', tone: 'active' },
  awaiting_approval: { label: 'Waiting for approval', icon: 'warn', tone: 'warn' },
  fixing: { label: 'Applying fix', icon: 'progress', tone: 'active' },
  verifying: { label: 'Checking recovery', icon: 'progress', tone: 'active' },
  resolved: { label: 'Resolved', icon: 'ok', tone: 'ok' },
  unresolved: { label: 'Not resolved', icon: 'bad', tone: 'bad' },
  rejected: { label: 'Rejected', icon: 'unknown', tone: 'unknown' },
  no_incident: { label: 'No incident found', icon: 'unknown', tone: 'unknown' },
  invalid: { label: 'Answer failed checks', icon: 'bad', tone: 'bad' },
  error: { label: 'Error', icon: 'bad', tone: 'bad' },
  critical: { label: 'Critical', icon: 'bad', tone: 'bad' },
  warning: { label: 'Warning', icon: 'warn', tone: 'warn' },
};

export const EVIDENCE_LOOK: Readonly<Record<EvidenceKind, { label: string; icon: IconName }>> = {
  service: { label: 'Service', icon: 'service' },
  dep: { label: 'Dependency', icon: 'dep' },
  alert: { label: 'Alert', icon: 'alert' },
  metric: { label: 'Metric', icon: 'metric' },
  log: { label: 'Log line', icon: 'log' },
  trace: { label: 'Trace', icon: 'trace' },
  deploy: { label: 'Deploy', icon: 'change' },
  rollback: { label: 'Rollback', icon: 'change' },
  flag: { label: 'Flag change', icon: 'change' },
  config: { label: 'Config change', icon: 'change' },
  restart: { label: 'Restart', icon: 'change' },
  scale: { label: 'Scaling', icon: 'change' },
  runbook: { label: 'Runbook', icon: 'runbook' },
  incident: { label: 'Past incident', icon: 'incident' },
};

const METRIC_LABELS: Readonly<Record<MetricName, string>> = {
  rps: 'Requests per second',
  error_rate: 'Error rate',
  p50_ms: 'p50 latency',
  p95_ms: 'p95 latency',
  p99_ms: 'p99 latency',
  pool_util: 'Pool use',
  queue_depth: 'Queue depth',
  restarts: 'Restarts',
};

export function metricLabel(metric: string): string {
  return Object.hasOwn(METRIC_LABELS, metric) ? METRIC_LABELS[metric as MetricName] : metric;
}

const trimmed = (value: number, digits: number): string => String(Number(value.toFixed(digits)));

/** A metric value with its unit: 0.312 as "31%", 680.4 as "680 ms", 13.57 as "13.6 req/s". */
export function formatMetric(metric: string, value: number): string {
  switch (metric) {
    case 'error_rate':
    case 'pool_util': {
      const percent = value * 100;
      return `${trimmed(percent, percent < 10 ? 1 : 0)}%`;
    }
    case 'p50_ms':
    case 'p95_ms':
    case 'p99_ms':
      return `${trimmed(value, value < 10 ? 1 : 0)} ms`;
    case 'rps':
      return `${trimmed(value, value < 100 ? 1 : 0)} req/s`;
    default:
      return trimmed(value, value < 10 ? 1 : 0);
  }
}

const CATEGORY_LABELS: Readonly<Record<Category, string>> = {
  bad_deploy: 'Bad deploy',
  slow_query: 'Slow database query',
  pool_exhaustion: 'Connection pool exhaustion',
  cache_outage: 'Cache outage',
  dependency_timeout: 'Dependency timeouts',
  bad_flag: 'Bad feature flag',
  crash_loop: 'Crash loop',
  traffic_spike: 'Traffic spike',
};

export function categoryLabel(category: string): string {
  return Object.hasOwn(CATEGORY_LABELS, category)
    ? CATEGORY_LABELS[category as Category]
    : category.replaceAll('_', ' ');
}

export type Tier = 'Edge' | 'Services' | 'Async' | 'Data';
export const TIERS: readonly Tier[] = ['Edge', 'Services', 'Async', 'Data'];

export function tierOf(kind: ServiceKind): Tier {
  switch (kind) {
    case 'frontend':
    case 'gateway':
      return 'Edge';
    case 'worker':
    case 'queue':
      return 'Async';
    case 'database':
    case 'cache':
      return 'Data';
    default:
      return 'Services';
  }
}

const FIX_WORDS: Readonly<Record<ProposedFix['action'], string>> = {
  rollback_deploy: 'rollback',
  restart_service: 'restart',
  set_flag: 'flag change',
  scale_service: 'scaling',
  none: 'fix',
};

/** "Approve rollback" on the button; the same word returns in {@link fixDone}. */
export function approveLabel(fix: ProposedFix): string {
  return `Approve ${FIX_WORDS[fix.action]}`;
}

/** "Rollback approved". */
export function fixDone(fix: ProposedFix, decision: 'approved' | 'rejected'): string {
  const word = FIX_WORDS[fix.action];
  return `${word.charAt(0).toUpperCase()}${word.slice(1)} ${decision}`;
}

/** The action, the target and every param: "rollback_deploy on checkout to v2.3.0". */
export function describeFix(fix: ProposedFix): string {
  const { to_version, flag, value, replicas } = fix.params;
  const base = `${fix.action} on ${fix.target}`;
  if (to_version !== undefined) return `${base} to ${to_version}`;
  if (flag !== undefined) return `${base} to turn ${flag} ${value ? 'on' : 'off'}`;
  if (replicas !== undefined) return `${base} to ${replicas} replicas`;
  return base;
}
