import { TestBed } from '@angular/core/testing';
import {
  FAULT_TYPES,
  INJECTION,
  INVALID,
  LONG_TEXT,
  MANY_STEPS,
  REJECTABLE,
  SCRIPTS,
  recordOf,
  rejectionEvents,
} from '../../testing/fixtures';
import { AnnouncerService } from './announcer.service';
import { evidenceKind } from './evidence';
import { incidentTitle } from './incident-source';
import { isTerminal, progressOf } from './incident-progress';
import { ShiftClockService } from './shift-clock.service';
import { ThemeService } from './theme.service';
import { formatDate, formatDuration, formatElapsed, tickToClock } from './time';

describe('time', () => {
  it('starts the simulated day at 08:00', () => {
    expect([0, 95, 960, 1440].map(tickToClock)).toEqual(['08:00', '09:35', '00:00', '08:00']);
  });
  it('writes elapsed time, durations and dates', () => {
    expect([0, 5_900, 161_000, 3_761_000].map(formatElapsed)).toEqual([
      '+0:00',
      '+0:05',
      '+2:41',
      '+1:02:41',
    ]);
    expect([84.2, 999.9, 5_240, 59_960, 161_000].map(formatDuration)).toEqual([
      '84 ms',
      '1.0 s',
      '5.2 s',
      '1 min',
      '2 min 41 s',
    ]);
    expect(formatDate('2026-12-07')).toBe('7 Dec 2026');
    expect(formatDate('soon')).toBe('soon');
  });
});

describe('evidenceKind', () => {
  it.each([
    ['service:api-gateway', 'service'],
    ['dep:checkout->payments', 'dep'],
    ['alert:checkout:error_rate_high:t88', 'alert'],
    ['metric:checkout:p99_ms:t66-95', 'metric'],
    ['log:checkout:t95:3', 'log'],
    ['trace:t95:2', 'trace'],
    ['change:deploy:checkout:v2.3.1', 'deploy'],
    ['change:rollback:checkout:v2.3.0:t97', 'rollback'],
    ['change:flag:new_pricing_engine:t80', 'flag'],
    ['change:config:search:cache_ttl_s:t70', 'config'],
    ['change:restart:redis:t3', 'restart'],
    ['change:scale:search:t3', 'scale'],
    ['runbook:redis-outage#mitigation', 'runbook'],
    ['incident:pm-007', 'incident'],
    ['log:checkout:t95:3 and more', null],
    ['http://example.test', null],
  ])('%s is %s', (id, kind) => expect(evidenceKind(id)).toBe(kind));
});

describe('progressOf and the scripted incidents', () => {
  it.each(SCRIPTS.map((script) => [script.key, script] as const))(
    '%s is a run the server could send',
    (_key, script) => {
      expect(script.events.map((e) => e.seq)).toEqual(script.events.map((_, i) => i));
      const times = script.events.map((e) => e.at_ms);
      expect(times).toEqual([...times].sort((a, b) => a - b));
      const progress = progressOf(script.events);
      expect(progress.closed).toBe(true);
      expect(isTerminal(progress.status)).toBe(true);
      expect(progress.runningStep).toBeNull();
      const returned = new Set(progress.steps.flatMap((s) => s.record.evidence_ids));
      for (const id of progress.diagnosis?.evidence ?? []) {
        expect(evidenceKind(id), id).not.toBeNull();
        expect(returned.has(id), id).toBe(true);
        expect(Object.hasOwn(script.evidence, id), id).toBe(true);
      }
    },
  );

  it('covers the hard cases', () => {
    expect(progressOf(MANY_STEPS.events).steps).toHaveLength(16);
    expect(progressOf(INVALID.events).diagnosis).toBeNull();
    expect(progressOf(INJECTION.events).steps[1]?.record.flags).toEqual(['possible_injection']);
    expect(progressOf(LONG_TEXT.events).diagnosis?.evidence).toHaveLength(8);
    expect(recordOf(REJECTABLE, rejectionEvents(REJECTABLE)).status).toBe('rejected');
    expect(FAULT_TYPES).toHaveLength(8);
  });

  it('knows the status between events', () => {
    const { events } = REJECTABLE;
    const after = (type: string) =>
      progressOf(events.slice(0, events.findIndex((e) => e.type === type) + 1));
    expect(after('step.started').runningStep?.tool).toBe('get_alerts');
    expect(after('step.started').status).toBe('investigating');
    expect(after('approval.decided').status).toBe('fixing');
    expect(after('fix.applied').status).toBe('verifying');
    expect(after('verification.finished').status).toBe('resolved');
    const refused = events.map((e) =>
      e.type === 'fix.applied' ? { ...e, data: { ...e.data, ok: false } } : e,
    );
    const applied = refused.findIndex((e) => e.type === 'fix.applied');
    expect(progressOf(refused.slice(0, applied + 1)).status).toBe('unresolved');
    const [step] = after('step.finished').steps;
    expect(step?.finishedAtMs).toBeGreaterThan(step?.startedAtMs ?? 0);
  });

  it('titles an incident from its alerts or the note', () => {
    expect(incidentTitle(recordOf(INJECTION).context)).toBe('payments: error rate high (+2 more)');
    const note = { tick: 1, clock: '08:01', alerts: [], note: 'x'.repeat(100) };
    expect(incidentTitle(note)).toHaveLength(80);
    expect(incidentTitle(null)).toBe('Investigation');
  });
});

describe('small services', () => {
  it('reads messages that arrive together as one', () => {
    vi.useFakeTimers();
    const announcer = TestBed.inject(AnnouncerService);
    announcer.announce('Step 1.');
    announcer.announce('Step 2.');
    vi.runAllTimers();
    expect(announcer.message()).toBe('Step 1. Step 2.');
    announcer.announce('Step 2.');
    expect(announcer.message()).toBe('');
    vi.runAllTimers();
    expect(announcer.message()).toBe('Step 2.');
    vi.useRealTimers();
  });

  it('shows no clock until a tick is known', () => {
    const clock = TestBed.inject(ShiftClockService);
    expect(clock.time()).toBeNull();
    clock.set(95);
    expect(clock.time()).toBe('09:35');
    clock.clear();
    expect(clock.tick()).toBeNull();
  });

  it('saves the chosen theme and applies it', () => {
    document.documentElement.setAttribute('data-theme', 'dark'); // as theme-init.js leaves it
    const theme = TestBed.inject(ThemeService);
    expect(theme.theme()).toBe('dark');
    theme.toggle();
    expect(theme.theme()).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(localStorage.getItem('nightshift.theme')).toBe('light');
    document.documentElement.removeAttribute('data-theme');
    localStorage.clear();
  });
});
