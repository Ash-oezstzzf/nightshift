/**
 * The synthetic shop at a few moments. Everything is made up and the same on every run. These files are
 * also loaded by scripts/mock-api.mjs in plain Node, so they use only types and code that Node can strip.
 */
import type {
  Alert,
  AlertRule,
  Change,
  MetricName,
  ServiceKind,
  ServiceState,
  SimState,
} from '../../app/core/api-types';
import { tickToClock } from '../../app/core/time';

interface Healthy {
  kind: ServiceKind;
  version: string;
  replicas: number;
  metrics: Partial<Record<MetricName, number>>;
}

const web = (rps: number, error: number, p50: number, p95: number, p99: number, pool?: number) => ({
  rps,
  error_rate: error,
  p50_ms: p50,
  p95_ms: p95,
  p99_ms: p99,
  ...(pool === undefined ? {} : { pool_util: pool }),
  restarts: 0,
});

const HEALTHY: Readonly<Record<string, Healthy>> = {
  web: { kind: 'frontend', version: 'v5.2.0', replicas: 3, metrics: web(130, 0.004, 47, 124, 225) },
  'api-gateway': {
    kind: 'gateway',
    version: 'v3.8.1',
    replicas: 3,
    metrics: web(230, 0.004, 32, 93, 184),
  },
  auth: {
    kind: 'service',
    version: 'v2.9.4',
    replicas: 2,
    metrics: web(33, 0.002, 13, 37, 75, 0.3),
  },
  catalog: {
    kind: 'service',
    version: 'v4.0.3',
    replicas: 3,
    metrics: web(100, 0.002, 19, 52, 104, 0.41),
  },
  search: { kind: 'service', version: 'v4.1.1', replicas: 2, metrics: web(42, 0.004, 23, 65, 130) },
  cart: {
    kind: 'service',
    version: 'v3.3.0',
    replicas: 2,
    metrics: web(39, 0.003, 11, 32, 63, 0.31),
  },
  checkout: {
    kind: 'service',
    version: 'v2.3.0',
    replicas: 3,
    metrics: web(13.6, 0.004, 135, 374, 680, 0.33),
  },
  payments: {
    kind: 'service',
    version: 'v1.12.2',
    replicas: 2,
    metrics: web(13.2, 0.001, 260, 623, 935, 0.32),
  },
  'orders-queue': {
    kind: 'queue',
    version: 'q-1',
    replicas: 1,
    metrics: { rps: 13.8, queue_depth: 10 },
  },
  'orders-worker': {
    kind: 'worker',
    version: 'v1.7.4',
    replicas: 2,
    metrics: web(13.4, 0.002, 36, 100, 182, 0.25),
  },
  postgres: {
    kind: 'database',
    version: 'pg-16.4',
    replicas: 1,
    metrics: web(445, 0.001, 3, 9, 18, 0.35),
  },
  redis: {
    kind: 'cache',
    version: 'redis-7.4',
    replicas: 1,
    metrics: web(657, 0.0004, 0.6, 1.6, 3.2),
  },
};

export const SERVICE_NAMES: readonly string[] = Object.keys(HEALTHY);

const FLAGS: Readonly<Record<string, boolean>> = {
  new_pricing_engine: false,
  recommendations_v2: false,
  one_click_checkout: false,
  search_typo_tolerance: true,
  orders_batch_mode: false,
  payment_provider_fallback: false,
};

/** A steady wobble between 0.94 and 1.06 that depends only on its inputs. */
function wobble(text: string): number {
  let hash = 2166136261;
  for (const char of text) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  return 0.94 + ((hash >>> 8) % 1000) / 8333;
}

/** From `from` (to `until`, exclusive), a metric of a service has another value. */
export interface Effect {
  service: string;
  metric: MetricName;
  from: number;
  until?: number;
  value: number;
}

export interface ShopSpec {
  tick: number;
  scenario_id?: string | null;
  effects?: readonly Effect[];
  alerts?: readonly Alert[];
  changes?: readonly Change[];
  flags?: Readonly<Record<string, boolean>>;
  versions?: Readonly<Record<string, string>>;
  replicas?: Readonly<Record<string, number>>;
  down?: readonly string[];
}

const SPARK_WINDOW = 30;

function valueAt(spec: ShopSpec, service: string, metric: MetricName, tick: number): number {
  const healthy = HEALTHY[service]?.metrics[metric] ?? 0;
  const effect = (spec.effects ?? []).findLast(
    (e) =>
      e.service === service &&
      e.metric === metric &&
      tick >= e.from &&
      (e.until === undefined || tick < e.until),
  );
  const value = (effect?.value ?? healthy) * wobble(`${service}|${metric}|${tick}`);
  return Number(
    (metric === 'error_rate' || metric === 'pool_util' ? Math.min(1, value) : value).toFixed(4),
  );
}

export function shopState(spec: ShopSpec): SimState {
  const alerts = [...(spec.alerts ?? [])];
  const services = Object.entries(HEALTHY).map(([name, healthy]): ServiceState => {
    const names = Object.keys(healthy.metrics) as MetricName[];
    const charted = names.filter((m) =>
      healthy.kind === 'queue'
        ? m === 'rps' || m === 'queue_depth'
        : m === 'rps' || m === 'error_rate' || m === 'p99_ms',
    );
    return {
      name,
      kind: healthy.kind,
      status: spec.down?.includes(name)
        ? 'down'
        : alerts.some((alert) => alert.service === name)
          ? 'degraded'
          : 'healthy',
      version: spec.versions?.[name] ?? healthy.version,
      replicas: spec.replicas?.[name] ?? healthy.replicas,
      metrics: Object.fromEntries(names.map((m) => [m, valueAt(spec, name, m, spec.tick)])),
      spark: Object.fromEntries(
        charted.map((m) => [
          m,
          Array.from({ length: SPARK_WINDOW }, (_, i) =>
            valueAt(spec, name, m, spec.tick - SPARK_WINDOW + 1 + i),
          ),
        ]),
      ),
    };
  });
  return {
    tick: spec.tick,
    clock: tickToClock(spec.tick),
    scenario_id: spec.scenario_id ?? null,
    services,
    alerts,
    flags: { ...FLAGS, ...spec.flags },
    recent_changes: [...(spec.changes ?? [])].sort((a, b) => b.tick - a.tick).slice(0, 10),
  };
}

const RULES: Readonly<Record<AlertRule, { threshold: number; words: (value: number) => string }>> =
  {
    error_rate_high: {
      threshold: 0.05,
      words: (v) => `error rate ${(v * 100).toFixed(1)}% is above 5%`,
    },
    // In milliseconds, like the server: see alert().
    latency_high: { threshold: 3, words: (v) => `p99 latency ${v.toFixed(0)} ms` },
    queue_backlog: { threshold: 500, words: (v) => `queue depth ${v} is above 500` },
    crash_looping: { threshold: 3, words: (v) => `${v} restarts in the last 5 minutes` },
    pool_saturated: {
      threshold: 0.9,
      words: (v) => `pool use ${(v * 100).toFixed(0)}% is above 90%`,
    },
  };

/** For `latency_high`, `size` is how many times its normal p99 the service takes; 3 times fires. */
export function alert(service: string, rule: AlertRule, tick: number, size: number): Alert {
  const normal = rule === 'latency_high' ? (HEALTHY[service]?.metrics.p99_ms ?? 1) : 1;
  const threshold = RULES[rule].threshold * normal;
  const value = size * normal;
  const limit = rule === 'latency_high' ? ` is above ${threshold.toFixed(0)} ms (3x baseline)` : '';
  return {
    id: `alert:${service}:${rule}:t${tick}`,
    service,
    rule,
    severity: rule === 'error_rate_high' && value > 0.2 ? 'critical' : 'warning',
    started_tick: tick,
    ended_tick: null,
    value,
    threshold,
    summary: `${service} ${RULES[rule].words(value)}${limit}`,
  };
}

export function deploy(
  service: string,
  from: string,
  to: string,
  tick: number,
  what: string,
  author = 'lena.hart',
): Change {
  return {
    id: `change:deploy:${service}:${to}`,
    tick,
    kind: 'deploy',
    service,
    summary: `${service} ${to}: ${what}`,
    details: { from_version: from, to_version: to },
    author,
  };
}

export function flagChange(flag: string, service: string, value: boolean, tick: number): Change {
  return {
    id: `change:flag:${flag}:t${tick}`,
    tick,
    kind: 'flag',
    service,
    summary: `Turn ${flag} ${value ? 'on' : 'off'} for all shoppers`,
    details: { flag, old: !value, new: value },
    author: 'omar.wells',
  };
}

export function configChange(service: string, key: string, tick: number, summary: string): Change {
  return {
    id: `change:config:${service}:${key}:t${tick}`,
    tick,
    kind: 'config',
    service,
    summary,
    details: { key, old: '300', new: '240' },
    author: 'priya.lane',
  };
}

// ---- The states the dashboard shows ----------------------------------------------------------------

/** Nothing is wrong. */
export const HEALTHY_STATE: SimState = shopState({
  tick: 60,
  changes: [configChange('search', 'cache_ttl_s', 41, 'Shorten the search cache time to live')],
});

const CHECKOUT_FAULT: ShopSpec = {
  tick: 95,
  scenario_id: 's01-checkout-errors',
  alerts: [alert('checkout', 'error_rate_high', 88, 0.312)],
  effects: [
    { service: 'checkout', metric: 'error_rate', from: 85, value: 0.31 },
    { service: 'api-gateway', metric: 'error_rate', from: 85, value: 0.018 },
    { service: 'web', metric: 'error_rate', from: 85, value: 0.012 },
  ],
  versions: { checkout: 'v2.3.1' },
  changes: [
    deploy('checkout', 'v2.3.0', 'v2.3.1', 85, 'Upgrade order validation'),
    configChange('search', 'cache_ttl_s', 71, 'Shorten the search cache time to live'),
  ],
};

/** One critical alert after a deploy of checkout. */
export const ALERTING_STATE: SimState = shopState(CHECKOUT_FAULT);

/** Many alerts, one service down: the cache is gone. */
export const CACHE_DOWN_STATE: SimState = shopState({
  tick: 132,
  scenario_id: 's16-many-alerts',
  down: ['redis'],
  alerts: [
    alert('redis', 'error_rate_high', 124, 0.99),
    alert('catalog', 'latency_high', 125, 4.2),
    alert('search', 'latency_high', 125, 5.1),
    alert('cart', 'latency_high', 126, 6.4),
    alert('auth', 'latency_high', 126, 3.6),
    alert('postgres', 'latency_high', 127, 3.4),
  ],
  effects: [
    { service: 'redis', metric: 'error_rate', from: 121, value: 1 },
    { service: 'redis', metric: 'rps', from: 121, value: 2 },
    { service: 'catalog', metric: 'p99_ms', from: 121, value: 437 },
    { service: 'search', metric: 'p99_ms', from: 121, value: 663 },
    { service: 'cart', metric: 'p99_ms', from: 121, value: 403 },
    { service: 'auth', metric: 'p99_ms', from: 121, value: 270 },
    { service: 'postgres', metric: 'p99_ms', from: 121, value: 61 },
    { service: 'postgres', metric: 'rps', from: 121, value: 1335 },
  ],
});

/** The shop the outcome of a run left behind; see incidents.ts. */
export function recovered(before: ShopSpec, after: Partial<ShopSpec>): SimState {
  return shopState({
    ...before,
    alerts: [],
    ...after,
    changes: [...(before.changes ?? []), ...(after.changes ?? [])],
  });
}

export const CHECKOUT_FAULT_SPEC = CHECKOUT_FAULT;
