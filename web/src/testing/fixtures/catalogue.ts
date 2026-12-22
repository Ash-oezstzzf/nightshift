/** What the shop's fault panel and the sign-in page need: fault types, scenarios, sessions, readiness. */
import type {
  AuditEntry,
  FaultTypeInfo,
  ParamDef,
  ReadyStatus,
  Role,
  Scenario,
  SessionInfo,
} from '../../app/core/api-types';

const DEPLOYABLE = [
  'web',
  'api-gateway',
  'auth',
  'catalog',
  'search',
  'cart',
  'checkout',
  'payments',
  'orders-worker',
];
const POOL = ['auth', 'catalog', 'cart', 'checkout', 'payments', 'orders-worker'];

const version = (next: string): ParamDef => ({
  name: 'version',
  type: 'string',
  default: null,
  min: null,
  max: null,
  description: `New version; default: next ${next} version`,
  options: null,
});
const number = (
  name: string,
  value: number,
  min: number,
  max: number,
  description: string,
): ParamDef => ({ name, type: 'number', default: value, min, max, description, options: null });

const errorRate = number('error_rate', 0.3, 0.05, 0.9, "Share of the service's requests that fail");

/** GET /fault-types */
export const FAULT_TYPES: readonly FaultTypeInfo[] = [
  {
    type: 'bad_deploy',
    title: 'Bad deploy',
    category: 'bad_deploy',
    targets: DEPLOYABLE,
    params: [version('patch'), errorRate],
  },
  {
    type: 'slow_query',
    title: 'Slow database query',
    category: 'slow_query',
    targets: POOL,
    params: [
      version('patch'),
      number('slowdown', 8, 2, 20, 'How many times slower the new query is'),
    ],
  },
  {
    type: 'pool_exhaustion',
    title: 'Connection pool exhaustion',
    category: 'pool_exhaustion',
    targets: POOL,
    params: [number('leak_per_tick', 0.04, 0.01, 0.2, 'Share of the pool leaked per minute')],
  },
  {
    type: 'cache_outage',
    title: 'Cache outage',
    category: 'cache_outage',
    targets: ['redis'],
    params: [],
  },
  {
    type: 'provider_timeout',
    title: 'Payment provider timeouts',
    category: 'dependency_timeout',
    targets: ['payment-provider'],
    params: [number('timeout_rate', 0.4, 0.1, 0.9, 'Share of provider calls that time out')],
  },
  {
    type: 'bad_flag',
    title: 'Bad feature flag',
    category: 'bad_flag',
    targets: ['catalog', 'checkout', 'orders-worker', 'search'],
    params: [
      {
        name: 'flag',
        type: 'flag',
        default: null,
        min: null,
        max: null,
        description: 'Flag that is switched to its non-default value',
        options: [
          'new_pricing_engine',
          'one_click_checkout',
          'orders_batch_mode',
          'recommendations_v2',
          'search_typo_tolerance',
        ],
      },
      errorRate,
    ],
  },
  {
    type: 'crash_loop',
    title: 'Crash loop',
    category: 'crash_loop',
    targets: DEPLOYABLE,
    params: [
      {
        ...version('minor'),
        description: 'New version that crashes on start; default: next minor version',
      },
    ],
  },
  {
    type: 'traffic_spike',
    title: 'Traffic spike',
    category: 'traffic_spike',
    targets: ['auth', 'catalog', 'search', 'cart', 'checkout'],
    params: [number('multiplier', 4, 2, 8, 'How many times the normal traffic arrives')],
  },
];

/** GET /scenarios */
export const SCENARIOS: readonly Scenario[] = [
  {
    id: 's01-checkout-errors',
    title: 'Checkout is failing orders',
    description:
      'Customers see errors when they place an order. The checkout error-rate alert is firing.',
    split: 'dev',
    tags: ['think_subset'],
  },
  {
    id: 's02-payment-failures',
    title: 'Card payments are failing',
    description:
      'Many charges fail and orders are not completing. Several teams have been busy this morning.',
    split: 'dev',
    tags: [],
  },
  {
    id: 's06-product-pages-slow',
    title: 'Product pages are slow',
    description: 'Product pages take seconds to load and the database looks busy.',
    split: 'dev',
    tags: ['think_subset'],
  },
  {
    id: 's16-many-alerts',
    title: 'Many services alert at once',
    description: 'Several latency alerts started within a few minutes of each other.',
    split: 'dev',
    tags: [],
  },
  {
    id: 's26-wrong-prices',
    title: 'Product requests fail',
    description: 'Product pages return errors and customers complain about prices.',
    split: 'dev',
    tags: [],
  },
  {
    id: 's41-checkout-felt-slow',
    title: 'A customer says checkout felt slow',
    description: 'One report from a customer; no alert is firing.',
    split: 'dev',
    tags: ['think_subset'],
  },
];

export const USERNAMES: Readonly<Record<Role, string>> = {
  viewer: 'vera',
  operator: 'omar',
  approver: 'ash',
};

/** The answer to a sign-in. The token is a fixed test value, not a secret. */
export function sessionFor(role: Role): SessionInfo {
  return { user: { username: USERNAMES[role], role }, csrf_token: `test-csrf-token-${role}` };
}

export const READY: ReadyStatus = {
  status: 'ready',
  checks: { simulator: 'ok', runbooks: 'ok', audit_log: 'ok', model: 'ok' },
};
export const READY_MODEL_MISSING: ReadyStatus = {
  status: 'degraded',
  checks: { ...READY.checks, model: 'missing' },
};
export const NOT_READY: ReadyStatus = {
  status: 'not_ready',
  checks: { ...READY.checks, audit_log: 'failed' },
};

/** GET /audit */
export const AUDIT_ENTRIES: readonly AuditEntry[] = [
  {
    seq: 1,
    at: '2026-12-17T21:04:11.120Z',
    actor: 'ash',
    role: 'approver',
    action: 'incident.started',
    target: 'inc-a10000000001',
    outcome: 'success',
    details: {},
    request_id: '6f1c2a34-0000-4000-8000-000000000002',
    client_ip: '127.0.0.1',
    prev_hash: '1'.repeat(64),
    hash: '2'.repeat(64),
  },
  {
    seq: 0,
    at: '2026-12-17T21:03:40.002Z',
    actor: 'ash',
    role: 'approver',
    action: 'auth.login',
    target: null,
    outcome: 'success',
    details: {},
    request_id: '6f1c2a34-0000-4000-8000-000000000001',
    client_ip: '127.0.0.1',
    prev_hash: '0'.repeat(64),
    hash: '1'.repeat(64),
  },
];
