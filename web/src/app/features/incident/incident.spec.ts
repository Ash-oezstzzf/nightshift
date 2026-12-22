import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { installDialog, pressEscape } from '../../../testing/dialog';
import { FakeEventSource } from '../../../testing/fake-event-source';
import {
  ERROR,
  INJECTION,
  INVALID,
  type IncidentScript,
  LONG_TEXT,
  MANY_STEPS,
  NO_INCIDENT,
  REJECTABLE,
  REJECTION_NOTE,
  RESOLVED,
  UNRESOLVED,
  eventsUntil,
  recordOf,
  rejectionEvents,
  sessionFor,
} from '../../../testing/fixtures';
import { FakeIntersectionObserver, installScrolling } from '../../../testing/intersection';
import { clean } from '../../../testing/text';
import { AnnouncerService } from '../../core/announcer.service';
import { ApiClient } from '../../core/api-client';
import { ApiProblem, type ApiProblemInit } from '../../core/api-problem';
import type { IncidentEvent, IncidentStatus, Role } from '../../core/api-types';
import { AuthService } from '../../core/auth.service';
import { ConnectionService } from '../../core/connection.service';
import { EVENT_SOURCE_FACTORY } from '../../core/event-stream.service';
import { IncidentPage } from './incident.page';
import { NEWS_MS, SETTLE_MS } from './incident-view';

const problem = (init: Partial<ApiProblemInit>): ApiProblem =>
  new ApiProblem({ status: 500, code: 'internal', message: 'No.', requestId: 'req-1', ...init });

/** The same run with one event's data changed. */
function changed<K extends IncidentEvent['type']>(
  events: readonly IncidentEvent[],
  type: K,
  data: Partial<Extract<IncidentEvent, { type: K }>['data']>,
): IncidentEvent[] {
  return events.map((e) =>
    e.type === type ? ({ ...e, data: { ...e.data, ...data } } as IncidentEvent) : e,
  );
}

describe('Incident view', () => {
  const api = {
    incident: vi.fn(),
    approve: vi.fn(),
    reject: vi.fn(),
    login: vi.fn(),
    eventsUrl: (id: string) => `/api/v1/incidents/${id}/events`,
  };
  const connection = { reportFailure: vi.fn(), server: signal('online') };
  let fixture: ComponentFixture<IncidentPage>;
  let page: HTMLElement;
  let scroll: ReturnType<typeof vi.fn>;
  let announce: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse(RESOLVED.openedAt));
    vi.stubGlobal('EventSource', FakeEventSource);
    installDialog();
    scroll = installScrolling();
    api.incident.mockReset().mockResolvedValue(recordOf(RESOLVED));
    api.approve.mockReset().mockResolvedValue(recordOf(RESOLVED));
    api.reject.mockReset().mockResolvedValue(recordOf(RESOLVED));
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiClient, useValue: api },
        { provide: ConnectionService, useValue: connection },
        { provide: EVENT_SOURCE_FACTORY, useValue: (url: string) => new FakeEventSource(url) },
      ],
    });
    announce = vi.spyOn(TestBed.inject(AnnouncerService), 'announce');
  });
  afterEach(() => {
    fixture.destroy();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  async function pass(ms: number): Promise<void> {
    await vi.advanceTimersByTimeAsync(ms);
    // Angular schedules its updates with timers too, which are fake here: whenStable() would never end.
    for (let round = 0; round < 3; round++) await vi.advanceTimersByTimeAsync(1);
  }
  async function send(events: readonly IncidentEvent[]): Promise<void> {
    events.forEach((event) => FakeEventSource.last.send(event));
    await pass(0);
  }
  async function open(events: readonly IncidentEvent[], role: Role = 'approver'): Promise<void> {
    api.login.mockResolvedValue(sessionFor(role));
    await TestBed.inject(AuthService).signIn('someone', 'x');
    fixture = TestBed.createComponent(IncidentPage);
    fixture.componentRef.setInput('id', RESOLVED.id);
    page = fixture.nativeElement as HTMLElement;
    document.body.append(page);
    await pass(0);
    FakeEventSource.last.connected();
    await send(events);
    if (events.length > 0) await pass(SETTLE_MS);
    await pass(0);
  }
  const waiting = (script: IncidentScript) => eventsUntil(script, 'approval.requested');
  const text = (selector: string): string => clean(page.querySelector(selector));
  const entries = (): string[] => [...page.querySelectorAll('.entry')].map(clean);
  const panel = (name: string): HTMLElement => {
    const title = [...page.querySelectorAll('h2')].find((h) => clean(h) === name);
    const section = title?.closest('section');
    if (!section) throw new Error(`no panel ${name}`);
    return section;
  };
  const button = (label: string, scope: ParentNode = page): HTMLButtonElement => {
    const found = [...scope.querySelectorAll('button')].find((b) => clean(b).startsWith(label));
    if (!found) throw new Error(`no button ${label}`);
    return found;
  };
  async function press(label: string, scope?: ParentNode): Promise<void> {
    button(label, scope).click();
    await pass(0);
  }
  const dialog = (): HTMLDialogElement => {
    const found = page.querySelector<HTMLDialogElement>('dialog[open]');
    if (!found) throw new Error('no open dialog');
    return found;
  };

  describe('outcomes', () => {
    it.each<[string, IncidentStatus, IncidentScript, readonly IncidentEvent[], string]>([
      ['resolved', 'resolved', RESOLVED, RESOLVED.events, 'Resolved'],
      ['unresolved', 'unresolved', UNRESOLVED, UNRESOLVED.events, 'Not resolved'],
      ['rejected', 'rejected', REJECTABLE, rejectionEvents(REJECTABLE), 'Rejected'],
      ['no incident', 'no_incident', NO_INCIDENT, NO_INCIDENT.events, 'No incident found'],
      ['invalid', 'invalid', INVALID, INVALID.events, 'Answer failed checks'],
      ['error', 'error', ERROR, ERROR.events, 'Error'],
      ['long text', 'resolved', LONG_TEXT, LONG_TEXT.events, 'Resolved'],
      ['16 steps', 'resolved', MANY_STEPS, MANY_STEPS.events, 'Resolved'],
    ])('%s: every step, the status and one h1', async (_name, _status, script, events, label) => {
      await open(events);
      expect(page.querySelectorAll('h1')).toHaveLength(1);
      expect(text('.incident-head app-status-pill')).toBe(label);
      expect(page.querySelectorAll('app-log-step')).toHaveLength(
        script.events.filter((e) => e.type === 'step.finished').length,
      );
      expect(entries().at(-1)).toContain(`Incident closed Status: ${label}.`);
      expect(page.querySelector('.entry--now')).toBeNull();
      expect(page.querySelector('.watch__entries--boxed')).toBeNull();
    });

    it('resolved: diagnosis, decision, recovery and postmortem', async () => {
      await open(RESOLVED.events);
      expect(text('h1')).toBe('checkout: error rate high');
      expect(text('.incident-head__opened')).toMatch(
        /^Opened at 09:35 in the shop\. Started by omar on 1\d Dec 2026, \d\d:\d\d\.$/,
      );
      expect(entries()[2]).toContain(
        'Step 2: query_metrics See when the errors started. Arguments: service=checkout metric=error_rate 1 metric found. Error rate: 31%, usually 0.4%, changed at 09:25.',
      );
      expect(clean(panel('Diagnosis'))).toContain('Service checkout Cause Bad deploy');
      expect(clean(panel('Diagnosis'))).toContain('Passed the checks. Every evidence ID');
      const fix = clean(panel('Proposed fix'));
      expect(fix).toContain('Roll back checkout to v2.3.0.');
      expect(fix).toContain('action rollback_deploy target checkout to_version v2.3.0');
      expect(fix).toContain('Rollback approved by replay-recorder at 09:35.');
      expect(fix).toContain('Rolled back checkout from v2.3.1 to v2.3.0.');
      expect(page.textContent).not.toContain('v2.3.0..');
      expect(entries().find((entry) => entry.includes('Fix applied'))).toContain(
        'Rolled back checkout from v2.3.1 to v2.3.0.',
      );
      const rows = [...panel('Recovery check').querySelectorAll('tbody tr')].map(clean);
      expect(rows[0]).toBe('checkout Error rate 31% 0.4% 2% OK');
      expect(clean(panel('Postmortem'))).toContain('Written by the agent.');
      expect(clean(panel('Postmortem'))).toContain('Follow-ups Add a test for order totals');
    });

    it('copies the postmortem as Markdown', async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      vi.stubGlobal('navigator', { clipboard: { writeText } });
      Object.defineProperty(window.navigator, 'clipboard', {
        value: { writeText },
        configurable: true,
      });
      await open(RESOLVED.events);
      await press('Copy as Markdown');
      expect(writeText).toHaveBeenCalledWith(recordOf(RESOLVED).postmortem?.markdown);
    });

    it('unresolved: says what failed and what still fires', async () => {
      await open(UNRESOLVED.events);
      const recovery = clean(panel('Recovery check'));
      expect(recovery).toContain("The shop didn't recover. Checked at 10:08.");
      expect(recovery).toContain('catalog p99 latency 790 ms 772 ms 156 ms Failed');
      expect(recovery).toContain('Still firing Alert alert:catalog:latency_high:t110');
      expect(clean(panel('Postmortem'))).toContain('Filled in from the record');
    });

    it('rejected: who, why, and that nothing changed', async () => {
      await open(rejectionEvents(REJECTABLE, 'ash', REJECTION_NOTE));
      const fix = clean(panel('Proposed fix'));
      expect(fix).toContain('Turn off the flag new_pricing_engine for catalog.');
      expect(fix).toContain('Flag change rejected by ash at 09:24. The shop was not changed.');
      expect(fix).toContain(REJECTION_NOTE);
    });

    it('no incident: the note, the finding and no fix', async () => {
      await open(NO_INCIDENT.events);
      expect(entries()[0]).toContain('A customer says checkout felt slow a few minutes ago.');
      expect(entries()[1]).toContain('No alerts found.');
      expect(clean(panel('Diagnosis'))).toContain('The agent found no incident.');
      expect(page.querySelector('#fix-title')).toBeNull();
    });

    it('invalid: both failed answers and why there is no fix', async () => {
      await open(INVALID.events);
      const diagnosis = clean(panel('Diagnosis'));
      expect(diagnosis).toContain(
        'No fix is offered because the answer failed the checks twice. Nothing in the shop was changed.',
      );
      expect(diagnosis).toContain("evidence 'log:checkout:t99:1' was not returned by any tool");
      expect(diagnosis).toContain('What was wrong with the second answer:');
    });

    it('invalid without a second try does not claim one', async () => {
      await open(changed(INVALID.events, 'diagnosis.checked', { retried: false }));
      expect(clean(panel('Diagnosis'))).toContain('because the answer failed the checks. Nothing');
      expect(clean(panel('Diagnosis'))).toContain('Failed the checks.');
    });

    it('error: the message and that nothing changed', async () => {
      await open(ERROR.events);
      expect(clean(panel('Diagnosis'))).toContain(
        'The model stopped answering, so this run ended. Start a new investigation. Nothing in the shop was changed.',
      );
    });

    it('error after the approval: asks to check the shop', async () => {
      const events = eventsUntil(RESOLVED, 'approval.decided');
      const last = events.at(-1)!;
      await open([
        ...events,
        { ...last, seq: last.seq + 1, type: 'error', data: { message: 'The fix failed.' } },
        { ...last, seq: last.seq + 2, type: 'incident.closed', data: { status: 'error' } },
      ]);
      expect(clean(panel('Proposed fix'))).toContain(
        'The fix failed. Check the shop before you start again.',
      );
    });

    it('a fix that did not run is not called applied', async () => {
      const events = changed(eventsUntil(RESOLVED, 'fix.applied'), 'fix.applied', {
        ok: false,
        message: 'Unknown version.',
      });
      await open(events);
      expect(text('.incident-head app-status-pill')).toBe('Not resolved');
      expect(clean(panel('Proposed fix'))).toContain("The fix didn't run: Unknown version.");
      expect(entries().at(-1)).toContain('Writing the postmortem...');
    });

    it('an incident without a fix says so', async () => {
      const until = eventsUntil(RESOLVED, 'diagnosis.ready');
      const last = until.at(-1)!;
      await open([
        ...until,
        { ...last, seq: last.seq + 1, type: 'incident.closed', data: { status: 'unresolved' } },
      ]);
      expect(clean(panel('Proposed fix'))).toContain('The agent proposes no fix');
    });

    it('16 steps: invalid and repeated calls and a corrected answer', async () => {
      await open(MANY_STEPS.events);
      expect(entries()[3]).toContain("Invalid call, not run The agent was told: unknown service '");
      expect(entries()[7]).toContain('Repeated call, not run again');
      expect(entries()[11]).toContain('No tool chosen');
      const diagnosis = clean(panel('Diagnosis'));
      expect(diagnosis).toContain('Passed the checks on the second try.');
      expect(diagnosis).toContain(
        "What was wrong with the first answer: evidence 'log:redis:t132:0'",
      );
    });

    it('a tool that failed says why', async () => {
      const [opened, started, finished] = RESOLVED.events;
      await open([
        opened!,
        started!,
        ...changed([finished!], 'step.finished', { ok: false, error: 'It took too long.' }),
      ]);
      expect(entries()[1]).toContain('The tool failed It took too long.');
    });
  });

  describe('hostile text', () => {
    it('explains the injection flag in the log and next to the decision', async () => {
      await open(waiting(INJECTION));
      expect(entries()[2]).toContain(
        'Possible prompt injection in this tool output. Treated as data.',
      );
      expect(clean(panel('Proposed fix'))).toContain('Possible prompt injection in step 2');
      await press('Approve flag change');
      expect(clean(dialog())).toContain('Possible prompt injection in step 2');
    });

    it('shows evidence and agent text as text', async () => {
      const summary = '<img src=x onerror=alert(1)>';
      const diagnosis = recordOf(INJECTION).diagnosis!;
      await open(
        changed(waiting(INJECTION), 'diagnosis.ready', {
          diagnosis: { ...diagnosis, root_cause: { ...diagnosis.root_cause, summary } },
        }),
      );
      expect(clean(panel('Diagnosis'))).toContain(summary);
      await press('Log line log:payments:t100:4');
      expect(clean(dialog())).toContain('<img src=x onerror=alert(1)>');
      expect(page.querySelector('img')).toBeNull();
      pressEscape(dialog());
      await pass(0);
      expect(page.querySelector('dialog[open]')).toBeNull();
    });
  });

  describe('while it runs', () => {
    it('shows a skeleton, then everything so far at once', async () => {
      await open([]);
      expect(text('h1')).toBe('Loading the incident');
      expect(text('[role="status"]')).toBe('Loading the incident');
      await send(eventsUntil(RESOLVED, 'step.finished'));
      expect(page.querySelector('.watch')).toBeNull();
      await pass(SETTLE_MS);
      expect(page.querySelectorAll('.entry')).toHaveLength(3);
      expect(entries().at(-1)).toContain('Choosing the next step...');
    });

    it('turns the running step into the finished one in place', async () => {
      await open(eventsUntil(RESOLVED, 'step.started'));
      const running = page.querySelectorAll('.entry')[1];
      expect(clean(running)).toContain('Step 1: get_alerts Start with what fired. Running...');
      await send(eventsUntil(RESOLVED, 'step.finished'));
      expect(page.querySelectorAll('.entry')[1]).toBe(running);
      expect(clean(running)).toContain('1 alert found.');
    });

    it.each<[IncidentEvent['type'], string]>([
      ['diagnosis.checked', 'Preparing the diagnosis...'],
      ['approval.decided', 'Applying the fix...'],
      ['fix.applied', 'Checking whether the shop recovered...'],
      ['verification.finished', 'Writing the postmortem...'],
    ])('after %s: %s', async (type, activity) => {
      await open(eventsUntil(RESOLVED, type));
      expect(entries().at(-1)).toContain(activity);
    });

    it('starts a new last line after every entry, so that the old one does not slide down', async () => {
      const [first, second] = [
        eventsUntil(RESOLVED, 'step.finished'),
        RESOLVED.events.slice(0, 5), // up to the end of the second step
      ];
      await open(first);
      const line = page.querySelector('.entry--now');
      expect(clean(line)).toContain('Choosing the next step...');
      await send(second.slice(first.length));
      const next = page.querySelector('.entry--now');
      expect(clean(next)).toContain('Choosing the next step...');
      expect(next).not.toBe(line);
    });

    it('after the last step it writes the diagnosis', async () => {
      const until = eventsUntil(RESOLVED, 'diagnosis.checked');
      await open(until.slice(0, -1));
      expect(entries().at(-1)).toContain('Writing the diagnosis...');
    });

    it('follows the end, but leaves a reader who scrolled away alone', async () => {
      await open(eventsUntil(RESOLVED, 'step.started'));
      expect(page.querySelector('.watch__entries--boxed')).not.toBeNull();
      FakeIntersectionObserver.show(true);
      await pass(0);
      scroll.mockClear();
      await send(eventsUntil(RESOLVED, 'step.finished'));
      expect(scroll).toHaveBeenCalled();
      FakeIntersectionObserver.show(false);
      await pass(0);
      scroll.mockClear();
      await send(RESOLVED.events.slice(0, 6));
      expect(scroll).not.toHaveBeenCalled();
      await press('Jump to latest');
      expect(scroll).toHaveBeenCalled();
      expect(document.activeElement?.classList).toContain('entry');
      FakeIntersectionObserver.show(true);
      await pass(0);
      expect(page.querySelector('.watch__jump')).toBeNull();
    });

    it('offers the way to the decision while its entry is out of sight', async () => {
      await open(waiting(RESOLVED));
      expect(page.querySelector('.watch__jump--decide')).toBeNull();
      FakeIntersectionObserver.show(false);
      await pass(0);
      await press('Go to the decision', page.querySelector('.watch__jump--decide')!);
      expect(document.activeElement?.id).toBe('fix-title');
      FakeIntersectionObserver.show(true);
      await pass(0);
      expect(page.querySelector('.watch__jump--decide')).toBeNull();
    });

    it('offers no way down to a reader who is already below the log, and does not pull them back', async () => {
      await open(eventsUntil(RESOLVED, 'step.started'));
      FakeIntersectionObserver.show(false);
      await pass(0);
      expect(page.querySelector('.watch__jump')).not.toBeNull();
      FakeIntersectionObserver.showAbove();
      await pass(0);
      expect(page.querySelector('.watch__jump')).toBeNull();
      scroll.mockClear();
      await send(eventsUntil(RESOLVED, 'step.finished'));
      expect(scroll).not.toHaveBeenCalled();
    });

    it('says that it reconnects, and why it gave up', async () => {
      await open(eventsUntil(RESOLVED, 'step.finished'));
      await pass(NEWS_MS);
      FakeEventSource.last.fail(false);
      await pass(NEWS_MS);
      expect(entries().at(-1)).toContain('Connection lost. Reconnecting.');
      expect(announce).toHaveBeenLastCalledWith('Connection lost. Reconnecting.');
      FakeEventSource.last.connected();
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith('Connected again.');
      api.incident.mockRejectedValue(problem({ status: 403, code: 'forbidden' }));
      FakeEventSource.last.fail(true);
      await pass(0);
      expect(text('.error-panel')).toContain('The live updates stopped.');
      expect(page.querySelectorAll('app-log-step')).toHaveLength(1);
      const before = FakeEventSource.instances.length;
      await press('Try again', page.querySelector('.error-panel')!);
      expect(FakeEventSource.instances).toHaveLength(before + 1);
    });

    it.each(['not_found', 'validation_error'] as const)('unknown incident (%s)', async (code) => {
      await open([]);
      api.incident.mockRejectedValue(problem({ status: 404, code }));
      FakeEventSource.last.fail(true);
      await pass(0);
      expect(text('h1')).toBe('Incident not found');
      expect(text('[role="alert"]')).toContain("There's no incident at this address.");
      expect(text('.incident-head a')).toBe('Shop');
      expect(clean(page)).not.toContain('Try again');
    });

    it('an incident that cannot be loaded offers another try', async () => {
      await open([]);
      api.incident.mockRejectedValue(problem({ status: 403, code: 'forbidden' }));
      FakeEventSource.last.fail(true);
      await pass(0);
      expect(text('h1')).toBe('Incident not available');
      expect(button('Try again')).toBeTruthy();
    });
  });

  describe('announcements', () => {
    it('sums up what was there, then reads new steps, and counts a crowd', async () => {
      await open(eventsUntil(RESOLVED, 'step.finished'));
      await pass(NEWS_MS);
      expect(announce).toHaveBeenCalledExactlyOnceWith('Investigating. 1 step in the watch log.');
      await send(RESOLVED.events.slice(0, 5));
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith('Step 2: query_metrics, 1 metric found.');
      await send(waiting(RESOLVED));
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith(
        '4 new steps, up to step 6. Diagnosis: checkout, Bad deploy. Waiting for approval.',
      );
      await send(RESOLVED.events);
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith('Resolved. The postmortem is ready.');
      expect(announce).toHaveBeenCalledTimes(4);
    });

    it('reads invalid, repeated and flagged steps for what they are', async () => {
      const upTo = (script: IncidentScript, step: number) =>
        script.events.filter((e) => e.seq <= step * 2);
      await open(upTo(MANY_STEPS, 2));
      await pass(NEWS_MS);
      await send(upTo(MANY_STEPS, 3));
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith('Step 3: query_metrics, invalid call.');
      await send(upTo(MANY_STEPS, 6));
      await pass(NEWS_MS);
      await send(upTo(MANY_STEPS, 7));
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith(
        'Step 7: get_alerts, repeated call, not run again.',
      );
    });

    it('mentions a possible injection and a failed answer', async () => {
      await open(INJECTION.events.slice(0, 3));
      await pass(NEWS_MS);
      await send(INJECTION.events.slice(0, 5));
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith(
        'Step 2: search_logs, 59 log lines found, 2 shown. Possible prompt injection.',
      );
      fixture.destroy();
      await open(INVALID.events.slice(0, 7));
      await pass(NEWS_MS);
      await send(INVALID.events);
      await pass(NEWS_MS);
      expect(announce).toHaveBeenLastCalledWith('Failed the checks twice. Answer failed checks.');
    });
  });

  describe('the decision', () => {
    const hash = recordOf(RESOLVED).proposal_sha256;

    it.each<[Role]>([['viewer'], ['operator']])('%s sees who can decide', async (role) => {
      await open(waiting(RESOLVED), role);
      expect(button('Approve rollback').disabled).toBe(true);
      expect(button('Reject fix').disabled).toBe(true);
      expect(text('#decision-hint')).toBe(
        `Your role (${role}) can't approve fixes. Ask someone with the approver role.`,
      );
    });

    it('approves with a note after naming exactly what runs', async () => {
      await open(waiting(RESOLVED));
      await press('Go to the decision');
      expect(document.activeElement?.id).toBe('fix-title');
      await press('Approve rollback');
      expect(clean(dialog().querySelector('h2'))).toBe(
        'Run rollback_deploy on checkout to v2.3.0?',
      );
      expect(clean(dialog())).toContain('action rollback_deploy target checkout to_version v2.3.0');
      const note = dialog().querySelector('textarea')!;
      note.value = 'Clear case.';
      note.dispatchEvent(new Event('input'));
      await press('Approve rollback', dialog());
      expect(api.approve).toHaveBeenCalledExactlyOnceWith(RESOLVED.id, {
        proposal_sha256: hash,
        note: 'Clear case.',
      });
      expect(page.querySelector('dialog[open]')).toBeNull();
      expect(document.activeElement?.id).toBe('fix-title');
      // The answer is here before the event.
      expect(clean(panel('Proposed fix'))).toContain('Rollback approved.');
      await send(eventsUntil(RESOLVED, 'approval.decided'));
      expect(clean(panel('Proposed fix'))).toContain('Rollback approved by replay-recorder');
    });

    it('keeps the room of the buttons after the decision, but not in a finished incident', async () => {
      await open(waiting(RESOLVED));
      await send(RESOLVED.events.slice(waiting(RESOLVED).length));
      expect(panel('Proposed fix').querySelector('.decision__state--held')).not.toBeNull();
      fixture.destroy();
      await open(RESOLVED.events);
      expect(panel('Proposed fix').querySelector('.decision__state--held')).toBeNull();
    });

    it('rejects, and says what that means first', async () => {
      await open(waiting(RESOLVED));
      await press('Reject fix');
      expect(clean(dialog())).toContain('the shop stays as it is and the incident closes');
      await press('Reject fix', dialog());
      expect(api.reject).toHaveBeenCalledExactlyOnceWith(RESOLVED.id, { proposal_sha256: hash });
      expect(clean(panel('Proposed fix'))).toContain(
        'Rollback rejected. The shop was not changed.',
      );
    });

    it('does nothing when the question is cancelled', async () => {
      await open(waiting(RESOLVED));
      await press('Approve rollback');
      await press('Cancel', dialog());
      expect(page.querySelector('dialog[open]')).toBeNull();
      expect(api.approve).not.toHaveBeenCalled();
    });

    it.each<[string, Partial<ApiProblemInit>, string]>([
      ['busy', { status: 409, code: 'busy' }, 'An investigation is already running.'],
      [
        'forbidden',
        { status: 403, code: 'forbidden' },
        "Your role (approver) can't approve fixes.",
      ],
      ['limited', { status: 429, code: 'rate_limited', retryAfterS: 30 }, 'Wait 30 seconds'],
      ['offline', { status: 0, code: 'offline' }, "Can't reach the Nightshift server."],
      ['server error', {}, 'Request ID: req-1.'],
    ])('%s: says so in the dialog, which stays open', async (_name, init, words) => {
      api.approve.mockRejectedValue(problem(init));
      await open(waiting(RESOLVED));
      await press('Approve rollback');
      await press('Approve rollback', dialog());
      expect(clean(dialog().querySelector('[role="alert"]'))).toContain(words);
      expect(button('Approve rollback', dialog()).disabled).toBe(false);
    });

    it.each<[string, Partial<ApiProblemInit>, string]>([
      ['stale', { code: 'stale_proposal', message: 'The shop was reset.' }, 'The shop was reset.'],
      ['wrong state', { code: 'wrong_state', message: 'Already decided.' }, 'Already decided.'],
    ])('%s: closes the question and asks to reload', async (_name, init, words) => {
      api.approve.mockRejectedValue(problem({ status: 409, ...init }));
      await open(waiting(RESOLVED));
      await press('Approve rollback');
      await press('Approve rollback', dialog());
      expect(page.querySelector('dialog[open]')).toBeNull();
      const fix = panel('Proposed fix');
      expect(clean(fix.querySelector('[role="alert"]'))).toContain(words);
      expect(clean(fix)).toContain('Your decision was not recorded.');
      expect(button('Reload the incident', fix)).toBeTruthy();
      expect(button('Approve rollback', fix).disabled).toBe(true);
      expect(button('Reject fix', fix).disabled).toBe(true);
      expect(document.activeElement?.id).toBe('fix-title');
    });

    it('checks the note before sending and shows what the server says about it', async () => {
      await open(waiting(RESOLVED));
      await press('Approve rollback');
      const type = (value: string): void => {
        const note = dialog().querySelector('textarea')!;
        note.value = value;
        note.dispatchEvent(new Event('input'));
      };
      type('x'.repeat(501));
      await press('Approve rollback', dialog());
      expect(clean(dialog())).toContain('Keep it to 500 characters.');
      expect(document.activeElement?.id).toBe('decision-note');
      expect(api.approve).not.toHaveBeenCalled();
      type('fine');
      api.approve.mockRejectedValue(
        problem({ status: 422, code: 'validation_error', fields: { note: 'Not this note.' } }),
      );
      await press('Approve rollback', dialog());
      expect(clean(dialog().querySelector('.field__error'))).toBe('Not this note.');
    });

    it('closes the question when someone else decides', async () => {
      await open(waiting(RESOLVED));
      await press('Approve rollback');
      await send(eventsUntil(RESOLVED, 'approval.decided'));
      expect(page.querySelector('dialog[open]')).toBeNull();
      expect(document.activeElement?.id).toBe('fix-title');
    });
  });

  it('starts over when the address names another incident', async () => {
    await open(RESOLVED.events);
    fixture.componentRef.setInput('id', ERROR.id);
    await pass(0);
    expect(text('h1')).toBe('Loading the incident');
    await send(ERROR.events);
    await pass(SETTLE_MS);
    expect(text('.incident-head app-status-pill')).toBe('Error');
  });
});
