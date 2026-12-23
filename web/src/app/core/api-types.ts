/**
 * TypeScript mirror of `src/nightshift/contracts.py` and the REST, SSE and replay shapes in SPEC
 * sections 10 and 11. Field names are the wire names (snake_case). Types only: no runtime code here.
 */

// ---- Shop ------------------------------------------------------------------------------------------

export type ServiceKind =
  'frontend' | 'gateway' | 'service' | 'worker' | 'queue' | 'database' | 'cache' | 'external';
export type HealthStatus = 'healthy' | 'degraded' | 'down' | 'unknown';
export type MetricName =
  'rps' | 'error_rate' | 'p50_ms' | 'p95_ms' | 'p99_ms' | 'pool_util' | 'queue_depth' | 'restarts';

export interface ServiceState {
  name: string;
  kind: ServiceKind;
  status: HealthStatus;
  version: string;
  replicas: number;
  /** The latest value of each metric the service reports. */
  metrics: Partial<Record<MetricName, number>>;
  /** The last values (one per tick, oldest first) of the charted metrics. */
  spark: Partial<Record<MetricName, number[]>>;
}

export type AlertRule =
  'error_rate_high' | 'latency_high' | 'queue_backlog' | 'crash_looping' | 'pool_saturated';
export type AlertSeverity = 'warning' | 'critical';

export interface Alert {
  id: string;
  service: string;
  rule: AlertRule;
  severity: AlertSeverity;
  started_tick: number;
  ended_tick: number | null;
  value: number;
  threshold: number;
  summary: string;
}

export type ChangeKind = 'deploy' | 'rollback' | 'flag' | 'config' | 'restart' | 'scale';

export interface Change {
  id: string;
  tick: number;
  kind: ChangeKind;
  service: string | null;
  /** Free text written by people: untrusted. */
  summary: string;
  details: Record<string, unknown>;
  author: string;
}

export interface SimState {
  tick: number;
  clock: string;
  scenario_id: string | null;
  /** The 12 services we run, in a fixed order (the external provider is not listed). */
  services: ServiceState[];
  /** Firing now. */
  alerts: Alert[];
  flags: Record<string, boolean>;
  /** Newest first, at most 10. */
  recent_changes: Change[];
}

/** An item of the `list_services` tool. */
export interface ServiceInfo {
  id: string;
  name: string;
  kind: ServiceKind;
  version: string;
  replicas: number;
  status: HealthStatus;
  depends_on: string[];
}

// ---- Scenarios and faults --------------------------------------------------------------------------

/** The public part of a scenario: never its faults or the right answer. */
export interface Scenario {
  id: string;
  title: string;
  description: string;
  split: 'dev' | 'heldout';
  tags: string[];
}

export type Category =
  | 'bad_deploy'
  | 'slow_query'
  | 'pool_exhaustion'
  | 'cache_outage'
  | 'dependency_timeout'
  | 'bad_flag'
  | 'crash_loop'
  | 'traffic_spike';

export type FaultType =
  | 'bad_deploy'
  | 'slow_query'
  | 'pool_exhaustion'
  | 'cache_outage'
  | 'provider_timeout'
  | 'bad_flag'
  | 'crash_loop'
  | 'traffic_spike';

export interface ParamDef {
  name: string;
  type: 'number' | 'string' | 'flag';
  default: number | string | null;
  min: number | null;
  max: number | null;
  description: string;
  /** The allowed values of a `flag` param; null for the other types. */
  options: string[] | null;
}

export interface FaultTypeInfo {
  type: FaultType;
  title: string;
  category: Category;
  targets: string[];
  params: ParamDef[];
}

export type FaultParamValue = number | string | boolean;

// ---- Agent answer, fix, verification, postmortem ---------------------------------------------------

export type FixActionName = 'rollback_deploy' | 'restart_service' | 'set_flag' | 'scale_service';

export interface RootCause {
  service: string;
  category: string;
  /** Written by the model: untrusted. */
  summary: string;
}

export interface FixParams {
  to_version?: string;
  flag?: string;
  value?: boolean;
  replicas?: number;
}

export interface ProposedFix {
  action: FixActionName | 'none';
  target: string;
  params: FixParams;
}

export interface Diagnosis {
  status: 'incident' | 'no_incident';
  root_cause: RootCause;
  evidence: string[];
  proposed_fix: ProposedFix;
  /** 0 to 1. */
  confidence: number;
}

export interface ActionResult {
  ok: boolean;
  action: string;
  target: string;
  params: FixParams;
  change_id: string | null;
  message: string;
  tick: number;
}

export interface Approval {
  decision: 'approved' | 'rejected';
  by: string;
  role: string;
  note: string | null;
  tick: number;
  at: string;
  proposal_sha256: string;
}

export interface RecoveryCheck {
  service: string;
  metric: string;
  baseline: number;
  before: number;
  after: number;
  threshold: number;
  ok: boolean;
  evidence_id: string;
}

export interface Verification {
  recovered: boolean;
  checked_at_tick: number;
  checks: RecoveryCheck[];
  /** Alert IDs. */
  still_firing: string[];
}

export interface TimelineEntry {
  tick: number;
  clock: string;
  event: string;
  evidence: string[];
}

export interface Postmortem {
  title: string;
  summary: string;
  timeline: TimelineEntry[];
  impact: string;
  root_cause: string;
  fix: string;
  follow_ups: string[];
  markdown: string;
  written_by: 'model' | 'template';
}

// ---- Investigation, events, incidents --------------------------------------------------------------

export interface AlertContext {
  tick: number;
  clock: string;
  alerts: Alert[];
  note: string | null;
}

export type StepKind = 'tool_call' | 'invalid' | 'duplicate' | 'final';

/** The envelope every tool answer has. The items are untrusted data. */
export interface ToolResult {
  tool: string;
  as_of_tick: number;
  items: Record<string, unknown>[];
  truncated: boolean;
  note: string | null;
  [extra: string]: unknown;
}

export interface StepRecord {
  /** 0, 1, 2 ... Show it as index + 1. */
  index: number;
  kind: StepKind;
  tool: string | null;
  arguments: Record<string, unknown>;
  /** Written by the model: untrusted. */
  reason: string;
  ok: boolean;
  error: string | null;
  evidence_ids: string[];
  result_preview: string;
  result: ToolResult | null;
  /** For example "possible_injection": instruction-like text in the tool output. */
  flags: string[];
  model_ms: number;
  tool_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
}

export interface ValidationReport {
  ok: boolean;
  retried: boolean;
  errors_first: string[];
  errors_retry: string[];
  invalid_evidence_first: string[];
}

export interface InvestigationResult {
  status: 'diagnosed' | 'invalid' | 'error';
  diagnosis: Diagnosis | null;
  first_answer: Record<string, unknown> | null;
  validation: ValidationReport;
  steps: StepRecord[];
  returned_ids: string[];
  tool_calls: number;
  model_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  wall_ms: number;
  model: string;
  think: boolean;
  step_mode: 'schema' | 'native';
  stopped_by: 'answer' | 'tool_budget' | 'step_budget' | 'token_budget' | 'time_budget' | 'error';
  error: string | null;
}

export type IncidentStatus =
  | 'investigating'
  | 'awaiting_approval'
  | 'fixing'
  | 'verifying'
  | 'resolved'
  | 'unresolved'
  | 'rejected'
  | 'no_incident'
  | 'invalid'
  | 'error';

export interface IncidentRecord {
  id: string;
  status: IncidentStatus;
  opened_tick: number;
  opened_at: string;
  started_by: string;
  scenario_id: string | null;
  proposal_sha256: string | null;
  context: AlertContext;
  investigation: InvestigationResult | null;
  diagnosis: Diagnosis | null;
  approval: Approval | null;
  action: ActionResult | null;
  verification: Verification | null;
  postmortem: Postmortem | null;
}

export interface IncidentSummary {
  id: string;
  status: IncidentStatus;
  opened_tick: number;
  opened_at: string;
  title: string;
}

/** The data each event type carries. */
export interface EventDataMap {
  'incident.opened': { context: AlertContext };
  'step.started': {
    index: number;
    tool: string | null;
    arguments: Record<string, unknown>;
    reason: string;
  };
  'step.finished': StepRecord;
  'diagnosis.checked': ValidationReport;
  'diagnosis.ready': {
    status: IncidentStatus;
    diagnosis: Diagnosis | null;
    proposal_sha256: string | null;
  };
  'approval.requested': { fix: ProposedFix; proposal_sha256: string };
  'approval.decided': Approval;
  'fix.applied': ActionResult;
  'verification.finished': Verification;
  'postmortem.ready': Postmortem;
  'incident.closed': { status: IncidentStatus };
  error: { message: string };
}

export type EventType = keyof EventDataMap;

export interface EventOf<K extends EventType> {
  type: K;
  incident_id: string;
  /** 0, 1, 2 ... per incident. */
  seq: number;
  /** Milliseconds since the incident opened. */
  at_ms: number;
  data: EventDataMap[K];
}

/** One event of an incident; `type` narrows `data`. */
export type IncidentEvent = { [K in EventType]: EventOf<K> }[EventType];

// ---- Session, readiness, errors --------------------------------------------------------------------

export type Role = 'viewer' | 'operator' | 'approver';

export interface UserInfo {
  username: string;
  role: Role;
}

export interface SessionInfo {
  user: UserInfo;
  csrf_token: string;
  /** Signed in with a temporary password: until it is replaced, other routes answer 403. */
  must_change_password: boolean;
}

export interface HealthInfo {
  status: 'ok';
}

export interface ReadyStatus {
  status: 'ready' | 'degraded' | 'not_ready';
  /** simulator, runbooks, audit_log, model: "ok", "unreachable", "missing" ... */
  checks: Record<string, string>;
}

export type ErrorCode =
  | 'validation_error'
  | 'unauthenticated'
  | 'forbidden'
  | 'csrf_failed'
  | 'not_found'
  | 'busy'
  | 'stale_proposal'
  | 'password_change_required'
  | 'wrong_state'
  | 'rate_limited'
  | 'payload_too_large'
  | 'unsupported_media_type'
  | 'model_unavailable'
  | 'internal';

export interface ApiError {
  code: ErrorCode;
  message: string;
  request_id: string;
  /** Validation errors: field path to message. */
  fields: Record<string, string>;
}

export interface ErrorEnvelope {
  error: ApiError;
}

export interface AuditEntry {
  seq: number;
  at: string;
  actor: string;
  role: string;
  action: string;
  target: string | null;
  outcome: 'success' | 'failure' | 'denied';
  details: Record<string, unknown>;
  request_id: string | null;
  client_ip: string | null;
  prev_hash: string;
  hash: string;
}

// ---- Request bodies and small answers --------------------------------------------------------------

export interface LoginRequest {
  username: string;
  password: string;
}

export interface PasswordRequest {
  current_password: string;
  new_password: string;
}

export interface ResetRequest {
  scenario_id?: string;
  seed?: number;
}

export interface FaultRequest {
  type: FaultType;
  target: string;
  params?: Record<string, FaultParamValue>;
  delay_ticks?: number;
}

export interface StartIncidentRequest {
  alert_id?: string;
  note?: string;
}

export interface StartIncidentResponse {
  incident_id: string;
}

export interface DecisionRequest {
  proposal_sha256: string;
  note?: string;
}

export interface PostmortemResponse {
  markdown: string;
  postmortem: Postmortem;
}

// ---- Replay files ----------------------------------------------------------------------------------

/** One item exactly as a tool returned it: untrusted data. */
export type EvidenceItem = Record<string, unknown>;

export interface ReplayIndexEntry {
  id: string;
  title: string;
  description: string;
  model: string;
  think: boolean;
  recorded_at: string;
  outcome: IncidentStatus;
  /** True for runs made by hand (the tests use them); absent on recordings of the real model. */
  sample?: boolean;
}

export interface ReplayFile {
  format: 'nightshift-replay/1';
  id: string;
  title: string;
  description: string;
  recorded_at: string;
  model: string;
  think: boolean;
  step_mode: 'schema' | 'native';
  scenario_id: string | null;
  outcome?: IncidentStatus;
  sample?: boolean;
  state_before: SimState;
  state_after: SimState | null;
  events: IncidentEvent[];
  evidence: Record<string, EvidenceItem>;
}
