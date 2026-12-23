import type { ProposedFix, StepRecord, ValidationReport } from '../../core/api-types';
import { type ApiProblem, describeProblem, forbiddenText } from '../../core/api-problem';
import type { Role } from '../../core/api-types';
import { formatDuration, tickToClock } from '../../core/time';
import { formatMetric, metricLabel } from '../../shared/labels';

/** What each tool returns, one and many. */
const ITEMS: Readonly<Record<string, readonly [string, string]>> = {
  list_services: ['service', 'services'],
  get_dependencies: ['dependency', 'dependencies'],
  get_alerts: ['alert', 'alerts'],
  query_metrics: ['metric', 'metrics'],
  search_logs: ['log line', 'log lines'],
  get_traces: ['trace', 'traces'],
  list_changes: ['change', 'changes'],
  search_past_incidents: ['past incident', 'past incidents'],
  search_runbooks: ['runbook section', 'runbook sections'],
};

/** "2 changes found", "No alerts found", "43 log lines found, 2 shown". Null when no tool answered. */
export function resultSummary(record: StepRecord): string | null {
  const { result, tool } = record;
  if (!record.ok || !result) return null;
  const [one, many] = (tool && Object.hasOwn(ITEMS, tool) && ITEMS[tool]) || ['item', 'items'];
  const shown = result.items.length;
  const total = typeof result['total'] === 'number' ? Math.max(result['total'], shown) : shown;
  const found = total === 0 ? `No ${many} found` : `${total} ${total === 1 ? one : many} found`;
  return total > shown ? `${found}, ${shown} shown` : found;
}

const MAX_READINGS = 3;

/** What query_metrics measured, in words: "Error rate: 31%, usually 0.4%, changed at 09:25". */
export function readings(record: StepRecord): string[] {
  if (record.tool !== 'query_metrics' || !record.result) return [];
  return record.result.items.slice(0, MAX_READINGS).flatMap((item) => {
    const { metric, current, baseline, change_tick: changed } = item;
    if (typeof metric !== 'string' || typeof current !== 'number') return [];
    const usual = typeof baseline === 'number' ? `, usually ${formatMetric(metric, baseline)}` : '';
    const since = typeof changed === 'number' ? `, changed at ${tickToClock(changed)}` : '';
    return [`${metricLabel(metric)}: ${formatMetric(metric, current)}${usual}${since}`];
  });
}

/** Tool arguments as `key=value`. A value that is not one plain word is quoted, as in JSON. */
export function argumentList(args: Readonly<Record<string, unknown>>): string[] {
  return Object.entries(args).map(([key, value]) => {
    const plain = typeof value === 'string' && /^[\w.:#>-]+$/.test(value);
    return `${key}=${plain ? value : JSON.stringify(value)}`;
  });
}

/** "Model 5.2 s, tool 14 ms, 2,132 tokens" */
export function stepMeta(record: StepRecord): string {
  const tokens = record.prompt_tokens + record.completion_tokens;
  const parts = [
    record.model_ms > 0 ? `model ${formatDuration(record.model_ms)}` : '',
    record.tool_ms > 0 ? `tool ${formatDuration(record.tool_ms)}` : '',
    tokens > 0 ? `${tokens.toLocaleString('en-US')} tokens` : '',
  ].filter(Boolean);
  const text = parts.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The fix as a sentence: "Roll back checkout to v2.3.0." */
export function fixSentence(fix: ProposedFix): string {
  const { to_version, flag, value, replicas } = fix.params;
  switch (fix.action) {
    case 'rollback_deploy':
      return `Roll back ${fix.target} to ${to_version ?? 'the version before'}.`;
    case 'restart_service':
      return `Restart ${fix.target}.`;
    case 'set_flag':
      return `Turn ${value ? 'on' : 'off'} the flag ${flag ?? ''} for ${fix.target}.`;
    case 'scale_service':
      return `Run ${fix.target} with ${replicas ?? 'more'} replicas.`;
    case 'none':
      return 'The agent proposes no fix.';
  }
}

/** Exactly what would run, field by field: action, target, then every parameter by its own name. */
export function fixFacts(fix: ProposedFix): { name: string; value: string }[] {
  return [
    { name: 'action', value: fix.action },
    { name: 'target', value: fix.target },
    ...Object.entries(fix.params).map(([name, value]) => ({ name, value: String(value) })),
  ];
}

export const INVALID_TWICE = 'No fix is offered because the answer failed the checks twice.';

/** How the answer did in the checks. */
export function validationSummary(report: ValidationReport): string {
  if (report.ok) {
    return report.retried ? 'Passed the checks on the second try.' : 'Passed the checks.';
  }
  return report.retried ? 'Failed the checks twice.' : 'Failed the checks.';
}

/** "steps 2 and 5" */
export function stepNames(indexes: readonly number[]): string {
  const numbers = indexes.map((index) => String(index + 1));
  const last = numbers.at(-1) ?? '';
  return numbers.length > 1
    ? `steps ${numbers.slice(0, -1).join(', ')} and ${last}`
    : `step ${last}`;
}

/** A message from the server as a sentence: some end with a full stop, some don't. */
export function asSentence(message: string): string {
  return /[.!?]$/.test(message) ? message : `${message}.`;
}

/** Why a decision was refused, for the person who made it. */
export function refusalText(problem: ApiProblem, role: Role | null): string {
  if (problem.code === 'forbidden' && role) return forbiddenText(role, 'approve fixes', 'approver');
  // The server knows more here, for example that the shop was reset since the proposal.
  if (problem.code === 'stale_proposal' && problem.message) return problem.message;
  const { what, action } = describeProblem(problem);
  const id =
    (problem.code === 'internal' || problem.code === 'unknown') && problem.requestId
      ? ` Request ID: ${problem.requestId}.`
      : '';
  return `${what} ${action}${id}`;
}

/** The most characters the model may write in a reason (STEP_SCHEMA on the server). It stops there. */
const REASON_LIMIT = 240;

/** A reason, with an ellipsis when the model ran into the limit in the middle of a sentence. */
export function reasonText(reason: string | null | undefined): string {
  if (!reason) return '';
  const cut = reason.length >= REASON_LIMIT && !/[.!?]$/.test(reason.trimEnd());
  return cut ? `${reason.replace(/[\s(,;:]+$/, '')}...` : reason;
}
