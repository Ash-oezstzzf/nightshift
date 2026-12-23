import { RESOLVED, recordOf } from '../../../testing/fixtures';
import type { ProposedFix, StepRecord } from '../../core/api-types';
import {
  argumentList,
  fixSentence,
  readings,
  reasonText,
  resultSummary,
  stepMeta,
  stepNames,
} from './words';

const step = recordOf(RESOLVED).investigation!.steps[1]!;
const withResult = (extra: object, tool = 'search_logs'): StepRecord => ({
  ...step,
  tool,
  result: { ...step.result!, items: [], ...extra },
});

describe('incident words', () => {
  it('sums up results', () => {
    expect(resultSummary(withResult({}))).toBe('No log lines found');
    expect(resultSummary(withResult({ items: [{}], total: 43 }))).toBe(
      '43 log lines found, 1 shown',
    );
    expect(resultSummary(withResult({ items: [{}] }, 'constructor'))).toBe('1 item found');
    expect(resultSummary({ ...step, ok: false })).toBeNull();
    expect(resultSummary({ ...step, result: null })).toBeNull();
  });

  it('reads metrics, and only what is a metric', () => {
    expect(
      readings(withResult({ items: [{ metric: 'rps', current: 5 }, {}] }, 'query_metrics')),
    ).toEqual(['Requests per second: 5 req/s']);
    expect(readings(withResult({ items: [{ metric: 'rps', current: 5 }] }))).toEqual([]);
  });

  it('writes arguments so that values stay apart', () => {
    expect(argumentList({ service: 'cart', query: 'a b', limit: 5 })).toEqual([
      'service=cart',
      'query="a b"',
      'limit=5',
    ]);
  });

  it('shows where the model ran out of room for its reason', () => {
    expect(reasonText('Standard first look')).toBe('Standard first look');
    expect(reasonText('')).toBe('');
    expect(reasonText(`${'a'.repeat(239)}.`)).toBe(`${'a'.repeat(239)}.`);
    expect(reasonText(`${'a'.repeat(238)} (`)).toBe(`${'a'.repeat(238)}...`);
  });

  it('leaves out what was not measured', () => {
    expect(
      stepMeta({ ...step, model_ms: 0, tool_ms: 14, prompt_tokens: 0, completion_tokens: 0 }),
    ).toBe('Tool 14 ms');
  });

  it.each<[ProposedFix, string]>([
    [{ action: 'restart_service', target: 'redis', params: {} }, 'Restart redis.'],
    [
      { action: 'scale_service', target: 'web', params: { replicas: 4 } },
      'Run web with 4 replicas.',
    ],
    [
      { action: 'set_flag', target: 'payments', params: { flag: 'f', value: true } },
      'Turn on the flag f for payments.',
    ],
    [{ action: 'none', target: 'none', params: {} }, 'The agent proposes no fix.'],
  ])('%o', (fix, words) => expect(fixSentence(fix)).toBe(words));

  it('names steps', () => {
    expect(stepNames([1])).toBe('step 2');
    expect(stepNames([1, 4, 6])).toBe('steps 2, 5 and 7');
  });
});
