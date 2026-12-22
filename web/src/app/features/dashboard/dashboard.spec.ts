import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import {
  ALERTING_STATE,
  AUDIT_ENTRIES,
  CACHE_DOWN_STATE,
  FAULT_TYPES,
  HEALTHY_STATE,
  SCENARIOS,
  sessionFor,
} from '../../../testing/fixtures';
import { installDialog, pressEscape } from '../../../testing/dialog';
import { ApiClient } from '../../core/api-client';
import { ApiProblem, type ApiProblemInit } from '../../core/api-problem';
import type { IncidentSummary, Role, SimState } from '../../core/api-types';
import { AuthService } from '../../core/auth.service';
import { ConnectionService } from '../../core/connection.service';
import { ShiftClockService } from '../../core/shift-clock.service';
import { DashboardPage } from './dashboard.page';
import { REFRESH_MS } from './shop-store';

const clean = (element: Element | null | undefined): string =>
  (element?.textContent ?? '').replace(/\s+/g, ' ').trim();

const problem = (init: Partial<ApiProblemInit>): ApiProblem =>
  new ApiProblem({ status: 500, code: 'internal', message: 'No.', requestId: 'req-1', ...init });

const incident = (status: IncidentSummary['status'], id = 'inc-a10000000001'): IncidentSummary => ({
  id,
  status,
  opened_tick: 95,
  opened_at: '2026-12-17T12:04:11.120Z',
  title: 'checkout: error rate high',
});

describe('Dashboard', () => {
  const api = {
    state: vi.fn(),
    incidents: vi.fn(),
    scenarios: vi.fn(),
    faultTypes: vi.fn(),
    audit: vi.fn(),
    resetShop: vi.fn(),
    injectFault: vi.fn(),
    advance: vi.fn(),
    startIncident: vi.fn(),
    login: vi.fn(),
  };
  const server = signal<'unknown' | 'online' | 'offline'>('online');
  const modelMissing = signal(false);
  const notReady = signal(false);
  const connection = {
    server,
    modelMissing,
    notReady,
    offline: () => server() === 'offline',
    checkNow: vi.fn(),
  };
  let fixture: ComponentFixture<DashboardPage>;
  let page: HTMLElement;

  beforeEach(() => {
    installDialog();
    Object.values(api).forEach((method) => method.mockReset());
    connection.checkNow.mockReset();
    api.state.mockResolvedValue(ALERTING_STATE);
    api.incidents.mockResolvedValue([]);
    api.scenarios.mockResolvedValue(SCENARIOS);
    api.faultTypes.mockResolvedValue(FAULT_TYPES);
    api.audit.mockResolvedValue(AUDIT_ENTRIES);
    server.set('online');
    modelMissing.set(false);
    notReady.set(false);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiClient, useValue: api },
        { provide: ConnectionService, useValue: connection },
      ],
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    fixture.destroy();
  });

  async function open(role: Role = 'operator', settle = true): Promise<void> {
    api.login.mockResolvedValue(sessionFor(role));
    await TestBed.inject(AuthService).signIn('someone', 'x');
    fixture = TestBed.createComponent(DashboardPage);
    page = fixture.nativeElement as HTMLElement;
    document.body.append(page);
    if (settle) await settled();
  }
  /** Lets the answers of the fake API arrive and the page render them. */
  async function settled(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
    }
  }
  const find = <T extends HTMLElement>(selector: string): T => {
    const element = page.querySelector<T>(selector);
    if (!element) throw new Error(`no ${selector}`);
    return element;
  };
  const panel = (name: string): HTMLElement => {
    const title = [...page.querySelectorAll('h2')].find((h) => clean(h) === name);
    const section = title?.closest('section');
    if (!section) throw new Error(`no panel ${name}`);
    return section;
  };
  const button = (label: string, scope: HTMLElement = page): HTMLButtonElement => {
    const found = [...scope.querySelectorAll('button')].find((b) => clean(b).startsWith(label));
    if (!found) throw new Error(`no button ${label}`);
    return found;
  };
  async function press(label: string, scope?: HTMLElement): Promise<void> {
    button(label, scope).click();
    await settled();
  }
  async function fill(selector: string, value: string): Promise<void> {
    const field = find<HTMLInputElement | HTMLSelectElement>(selector);
    field.value = value;
    field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input'));
    await fixture.whenStable();
  }

  describe('the shop', () => {
    it('shows placeholders until everything is here, then the page in one piece', async () => {
      let answer: (state: SimState) => void = () => undefined;
      api.state.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      await open();
      expect(clean(find('[role="status"]'))).toBe('Loading the shop');
      expect(page.querySelectorAll('.tile-placeholder')).toHaveLength(12);
      expect(page.querySelector('.panel')).toBeNull();
      answer(ALERTING_STATE);
      await settled();
      expect(page.querySelector('.tile-placeholder')).toBeNull();
      expect(page.querySelectorAll('.tile')).toHaveLength(12);
    });

    it('groups the services by tier and sums them up', async () => {
      await open();
      expect(clean(find('.shop-head__summary'))).toBe(
        '1 of 12 services needs attention. 1 alert is firing. Scenario: Checkout is failing orders.',
      );
      expect(
        [...page.querySelectorAll('.tier')].map((t) => t.querySelectorAll('.tile').length),
      ).toEqual([2, 6, 2, 2]);
      const checkout = find('.tile--degraded');
      expect(clean(checkout)).toMatch(
        /^checkout ServiceDegradedv2\.3\.13 replicasErrors\d+%p99\d+ msReq\/s[\d.]+$/,
      );
      expect(checkout.querySelector('svg.sparkline--bad .sparkline__anomaly')).not.toBeNull();
      expect(TestBed.inject(ShiftClockService).tick()).toBe(95);
    });

    it('takes the latency threshold from the alert, and says when a service is down', async () => {
      api.state.mockResolvedValue(CACHE_DOWN_STATE);
      await open();
      expect(clean(find('.tile--down'))).toContain('redis CacheDown');
      const cart = button('cart').closest('.tile');
      expect(cart?.querySelector('[aria-label^="p99"] .sparkline__anomaly')).not.toBeNull();
      expect(cart?.querySelector('[aria-label^="Error rate"] .sparkline__anomaly')).toBeNull();
    });

    it('opens the details of a service and gives focus back', async () => {
      await open();
      const tile = button('checkout');
      tile.focus();
      tile.click();
      await settled();
      const dialog = find<HTMLDialogElement>('app-service-dialog dialog');
      expect(dialog.open).toBe(true);
      expect(document.activeElement?.id).toBe('service-title');
      expect(clean(dialog)).toContain('Service running v2.3.1 on 3 replicas.');
      expect(clean(dialog)).toContain('checkout error rate 31.2% is above 5%, since 09:28');
      expect(clean(dialog)).toContain('Pool use3');
      expect(clean(dialog)).toContain('Deploy of checkout by lena.hart');
      pressEscape(dialog);
      await settled();
      expect(dialog.open).toBe(false);
      expect(document.activeElement).toBe(tile);
    });

    it('shows text from the API as text', async () => {
      const markup = '<img src=x onerror=alert(1)>';
      const [change] = ALERTING_STATE.recent_changes;
      const [alert] = ALERTING_STATE.alerts;
      if (!change || !alert) throw new Error('fixture');
      api.state.mockResolvedValue({
        ...ALERTING_STATE,
        recent_changes: [{ ...change, summary: markup, author: markup }],
        alerts: [{ ...alert, summary: markup }],
      });
      api.incidents.mockResolvedValue([{ ...incident('resolved'), title: markup }]);
      await open();
      expect(page.querySelector('img')).toBeNull();
      expect(clean(panel('Recent changes'))).toContain(markup);
      expect(clean(panel('Firing alerts'))).toContain(markup);
      expect(clean(panel('Incidents'))).toContain(markup);
    });

    it('says so when nothing fires, changed or was investigated', async () => {
      api.state.mockResolvedValue({ ...HEALTHY_STATE, recent_changes: [] });
      api.audit.mockResolvedValue([]);
      await open('approver');
      expect(clean(find('.shop-head__summary'))).toBe(
        'All 12 services are healthy. No alerts are firing.',
      );
      expect(clean(panel('Firing alerts'))).toContain('All quiet. No alerts are firing.');
      expect(clean(panel('Incidents'))).toContain(
        'No incidents yet. When an alert fires, start an investigation from it.',
      );
      expect(clean(panel('Recent changes'))).toContain('Nothing was changed recently.');
      expect(clean(panel('Audit log'))).toContain('Nothing is recorded yet.');
    });
  });

  describe('problems', () => {
    it('shows one error for the page and starts over on Try again', async () => {
      api.state.mockRejectedValueOnce(problem({}));
      await open();
      expect(clean(find('[role="alert"]'))).toContain('Something went wrong on the server.');
      expect(clean(find('[role="alert"]'))).toContain('req-1');
      expect(page.querySelector('.panel')).toBeNull();
      await press('Try again');
      expect(page.querySelector('[role="alert"]')).toBeNull();
      expect(page.querySelectorAll('.tile')).toHaveLength(12);
    });

    it('says how long to wait after too many requests', async () => {
      api.state.mockRejectedValue(problem({ status: 429, code: 'rate_limited', retryAfterS: 30 }));
      await open();
      expect(clean(find('[role="alert"]'))).toContain('Wait 30 seconds, then try again.');
    });

    it('keeps the rest of the page when one part fails, and loads that part again', async () => {
      api.incidents.mockRejectedValueOnce(problem({}));
      api.scenarios.mockRejectedValueOnce(problem({}));
      api.faultTypes.mockRejectedValueOnce(problem({}));
      api.audit.mockRejectedValueOnce(problem({}));
      await open('approver');
      expect(page.querySelectorAll('.tile')).toHaveLength(12);
      expect(page.querySelectorAll('app-error-panel')).toHaveLength(4);
      for (let i = 0; i < 4; i++) await press('Try again');
      expect(page.querySelector('app-error-panel')).toBeNull();
      expect(clean(panel('Audit log'))).toContain('auth.login');
    });

    it('keeps what it knows while the server is away, and reloads when it is back', async () => {
      await open();
      server.set('offline');
      await settled();
      expect(page.querySelectorAll('.tile')).toHaveLength(12);
      expect(button('Investigate').disabled).toBe(true);
      expect(clean(panel('Shop controls'))).toContain("The server can't be reached.");
      api.state.mockResolvedValue(CACHE_DOWN_STATE);
      server.set('online');
      await settled();
      expect(clean(find('.shop-head__summary'))).toContain('6 alerts are firing.');
      expect(api.state).toHaveBeenCalledTimes(2);
    });

    it('keeps its placeholders until every answer is here, also when the first is an error', async () => {
      let answer: (scenarios: typeof SCENARIOS) => void = () => undefined;
      api.scenarios.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      api.state.mockRejectedValue(problem({}));
      await open();
      expect(page.querySelector('app-error-panel')).toBeNull();
      expect(page.querySelectorAll('.tile-placeholder')).toHaveLength(12);
      answer(SCENARIOS);
      await settled();
      expect(page.querySelectorAll('app-error-panel')).toHaveLength(1);
      expect(page.querySelector('.tile-placeholder')).toBeNull();
    });

    it('says nothing about an ended session: the sign-in page does', async () => {
      api.state.mockRejectedValue(problem({ status: 401, code: 'unauthenticated' }));
      await open();
      expect(page.querySelector('[role="alert"]')).toBeNull();
    });

    it('says nothing about a temporary password: the page for it does', async () => {
      api.state.mockRejectedValue(problem({ status: 403, code: 'password_change_required' }));
      await open();
      expect(page.querySelector('.error-panel')).toBeNull();
    });

    it('leaves the offline message to the banner', async () => {
      server.set('offline');
      api.state.mockRejectedValue(problem({ status: 0, code: 'offline' }));
      await open();
      expect(page.querySelector('[role="alert"]')).toBeNull();
      expect(clean(page)).toContain('The shop appears here when the server is back.');
    });

    it('drops answers that arrive after the page is gone', async () => {
      let answer: (state: SimState) => void = () => undefined;
      api.state.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      await open();
      fixture.destroy();
      answer(ALERTING_STATE);
      await new Promise((resolve) => setTimeout(resolve));
      expect(TestBed.inject(ShiftClockService).tick()).toBeNull();
    });
  });

  describe('alerts and investigations', () => {
    it('puts the critical alert first and starts an investigation from it', async () => {
      api.state.mockResolvedValue(CACHE_DOWN_STATE);
      api.startIncident.mockResolvedValue({ incident_id: 'inc-b10000000001' });
      const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
      await open();
      const rows = [...page.querySelectorAll('.alert')].map(clean);
      expect(rows).toHaveLength(6);
      expect(rows[0]).toContain('Criticalredis error rate 99.0% is above 5%');
      expect(rows[0]).toContain('Since 10:04, for 8 minutes');
      expect(rows[1]).toContain('catalog p99 latency 437 ms is above 312 ms (3x baseline)');
      await press('Investigate');
      expect(api.startIncident).toHaveBeenCalledWith({
        alert_id: 'alert:redis:error_rate_high:t124',
      });
      expect(navigate).toHaveBeenCalledWith(['/incidents', 'inc-b10000000001']);
    });

    it('starts one investigation, however often the button is pressed', async () => {
      let answer: (value: { incident_id: string }) => void = () => undefined;
      api.startIncident.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
      await open();
      await press('Investigate');
      expect(button('Starting...').getAttribute('aria-disabled')).toBe('true');
      await press('Starting...');
      expect(api.startIncident).toHaveBeenCalledTimes(1);
      answer({ incident_id: 'inc-b10000000001' });
      await settled();
      expect(button('Investigate').getAttribute('aria-disabled')).toBeNull();
    });

    it.each([
      [
        'viewer',
        "Your role (viewer) can't start investigations. Ask someone with the operator role.",
      ],
      ['model', "Investigations need the model, and it isn't available."],
      ['not ready', 'The server failed one of its checks.'],
      ['running', 'An investigation is already running. Wait for it to finish.'],
    ])('disables Investigate with the reason: %s', async (why, reason) => {
      modelMissing.set(why === 'model');
      notReady.set(why === 'not ready');
      if (why === 'running') api.incidents.mockResolvedValue([incident('fixing')]);
      await open(why === 'viewer' ? 'viewer' : 'operator');
      const investigate = button('Investigate');
      expect(investigate.disabled).toBe(true);
      const id = investigate.getAttribute('aria-describedby');
      expect(clean(document.getElementById(id ?? ''))).toContain(reason);
      const link = panel('Firing alerts').querySelector('a');
      expect(link?.getAttribute('href') ?? null).toBe(
        why === 'running' ? '/incidents/inc-a10000000001' : null,
      );
    });

    it('explains a refusal and looks at the server again', async () => {
      await open();
      api.startIncident.mockRejectedValueOnce(problem({ status: 409, code: 'busy' }));
      await press('Investigate');
      expect(clean(panel('Firing alerts'))).toContain('An investigation is already running.');
      expect(api.incidents).toHaveBeenCalledTimes(2);

      api.startIncident.mockRejectedValueOnce(problem({ status: 503, code: 'model_unavailable' }));
      await press('Investigate');
      expect(clean(panel('Firing alerts'))).toContain("The model isn't available.");
      expect(connection.checkNow).toHaveBeenCalled();

      api.startIncident.mockRejectedValueOnce(problem({ status: 404, code: 'not_found' }));
      await press('Investigate');
      expect(api.state).toHaveBeenCalledTimes(2);
    });

    it('starts from a note, after checking it', async () => {
      api.startIncident.mockResolvedValue({ incident_id: 'inc-b10000000001' });
      const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
      await open();
      await press('Start investigation');
      expect(clean(find('#note-error'))).toBe('Describe the problem first.');
      expect(document.activeElement?.id).toBe('note');
      await fill('#note', 'x'.repeat(501));
      expect(clean(find('#note-error'))).toBe('Keep it to 500 characters.');
      expect(clean(find('#note-hint'))).toContain('501 of 500');
      await fill('#note', 'a\u0007b');
      expect(clean(find('#note-error'))).toContain('Remove the control characters.');
      expect(api.startIncident).not.toHaveBeenCalled();
      await fill('#note', '  The cart is slow.  ');
      await press('Start investigation');
      expect(api.startIncident).toHaveBeenCalledWith({ note: 'The cart is slow.' });
      expect(navigate).toHaveBeenCalled();
    });

    it("puts the server's words about the note on the note, and others in the panel", async () => {
      await open();
      await fill('#note', 'Slow');
      api.startIncident.mockRejectedValueOnce(
        problem({ status: 422, code: 'validation_error', fields: { note: 'Too short.' } }),
      );
      await press('Start investigation');
      expect(clean(find('#note-error'))).toBe('Too short.');
      await fill('#note', 'Slower');
      expect(page.querySelector('#note-error')).toBeNull();
      api.startIncident.mockRejectedValueOnce(problem({ status: 409, code: 'busy' }));
      await press('Start investigation');
      expect(clean(panel('Report a problem').querySelector('[role="alert"]'))).toContain(
        'An investigation is already running.',
      );
    });

    it('lists incidents with links, and looks again while one is running', async () => {
      api.incidents.mockResolvedValue([incident('investigating')]);
      await open('approver');
      const row = find('.incident-row');
      expect(clean(row)).toMatch(
        /^checkout: error rate high ?Investigating ?17 Dec 2026, \d\d:\d\d$/,
      );
      expect(row.querySelector('a')?.getAttribute('href')).toBe('/incidents/inc-a10000000001');
      fixture.destroy();

      vi.useFakeTimers();
      await TestBed.inject(AuthService).signIn('someone', 'x');
      fixture = TestBed.createComponent(DashboardPage);
      page = fixture.nativeElement as HTMLElement;
      await vi.advanceTimersByTimeAsync(10);
      const before = api.incidents.mock.calls.length;
      api.incidents.mockResolvedValue([incident('resolved')]);
      await vi.advanceTimersByTimeAsync(REFRESH_MS);
      expect(api.incidents.mock.calls.length).toBe(before + 1);
      await vi.advanceTimersByTimeAsync(3 * REFRESH_MS);
      expect(api.incidents.mock.calls.length).toBe(before + 1);
    });

    it('jumps to the alerts', async () => {
      await open();
      await press('Go to the alerts');
      expect(document.activeElement?.id).toBe('alerts-title');
    });
  });

  describe('roles', () => {
    it('tells a viewer why there are no controls', async () => {
      await open('viewer');
      const controls = panel('Shop controls');
      expect(clean(controls)).toBe(
        "Shop controls Your role (viewer) can't change the shop. Ask someone with the operator role.",
      );
      expect(controls.querySelector('button, input, select')).toBeNull();
      const report = panel('Report a problem');
      const reason =
        "Your role (viewer) can't start investigations. Ask someone with the operator role.";
      expect(clean(report)).toContain(reason);
      expect(button('Start investigation', report).disabled).toBe(true);
      const note = find<HTMLTextAreaElement>('#note');
      expect(note.disabled).toBe(true);
      expect(clean(page.querySelector(`#${note.getAttribute('aria-describedby')}`))).toBe(reason);
      expect(clean(panel('Audit log'))).toBe('Audit log Only approvers can read the audit log.');
      expect(api.faultTypes).not.toHaveBeenCalled();
      expect(api.audit).not.toHaveBeenCalled();
    });

    it('gives an operator the controls and an approver the audit log too', async () => {
      await open('operator');
      expect(button('Inject fault').disabled).toBe(false);
      expect(find<HTMLTextAreaElement>('#note').disabled).toBe(false);
      expect(clean(panel('Audit log'))).toBe('Audit log Only approvers can read the audit log.');
      expect(api.audit).not.toHaveBeenCalled();
      fixture.destroy();
      await open('approver');
      const rows = [...panel('Audit log').querySelectorAll('tbody tr')].map(clean);
      expect(rows[0]).toContain('ash (approver)investigation.started inc-a10000000001 Done');
      expect(rows[1]).toContain('auth.loginNone Done');
    });
  });

  describe('shop controls', () => {
    it('advances the time and says what happened', async () => {
      await open('approver');
      api.advance.mockResolvedValue({ ...ALERTING_STATE, tick: 100, clock: '09:40' });
      await press('Advance 5 minutes');
      expect(api.advance).toHaveBeenCalledWith(5);
      expect(clean(find('app-time-control'))).toContain('It is 09:40 in the shop');
      expect(TestBed.inject(ShiftClockService).tick()).toBe(100);
      expect(api.audit).toHaveBeenCalledTimes(2);

      api.advance.mockRejectedValue(
        problem({ status: 409, code: 'wrong_state', message: 'The simulated day has ended.' }),
      );
      await press('Advance 10 minutes');
      expect(clean(find('app-time-control [role="alert"]'))).toContain(
        'The simulated day has ended.Reset the shop or load a scenario.',
      );
    });

    it('loads the picked scenario', async () => {
      await open();
      await press('Load scenario');
      expect(clean(find('#scenario-error'))).toBe('Pick a scenario first.');
      expect(document.activeElement?.id).toBe('scenario');
      await fill('#scenario', 's16-many-alerts');
      expect(clean(find('#scenario-hint'))).toContain('Several latency alerts started');
      api.resetShop.mockResolvedValue(CACHE_DOWN_STATE);
      await press('Load scenario');
      expect(api.resetShop).toHaveBeenCalledWith({ scenario_id: 's16-many-alerts' });
      expect(clean(find('.shop-head__summary'))).toContain('Many services alert at once');
    });

    it('resets only after a confirmation, and stays open when it fails', async () => {
      api.incidents.mockResolvedValue([incident('awaiting_approval')]);
      await open();
      const dialog = find<HTMLDialogElement>('app-shop-controls dialog');
      await press('Reset shop');
      expect(dialog.open).toBe(true);
      expect(clean(dialog)).toContain("Its fix can't run on the new shop.");
      await press('Cancel', dialog);
      expect(dialog.open).toBe(false);
      expect(api.resetShop).not.toHaveBeenCalled();

      await press('Reset shop');
      api.resetShop.mockRejectedValueOnce(problem({ status: 409, code: 'busy' }));
      await press('Reset shop', dialog);
      expect(clean(dialog.querySelector('[role="alert"]'))).toBe(
        'An investigation is already running. Wait for it to finish.',
      );
      api.resetShop.mockResolvedValue(HEALTHY_STATE);
      await press('Reset shop', dialog);
      expect(api.resetShop).toHaveBeenLastCalledWith();
      expect(dialog.open).toBe(false);
      expect(clean(find('.shop-head__summary'))).toContain('All 12 services are healthy.');
    });
  });

  describe('fault form', () => {
    const options = (selector: string): string[] =>
      [...find<HTMLSelectElement>(selector).options].map((option) => option.value).slice(1);

    it('builds its fields from the fault type', async () => {
      await open();
      expect(page.querySelector('#fault-target')).toBeNull();
      await fill('#fault-type', 'bad_deploy');
      expect(options('#fault-target')).toEqual(FAULT_TYPES[0]?.targets);
      expect(find<HTMLInputElement>('#fault-error_rate').value).toBe('0.3');
      expect(clean(find('#fault-error_rate-hint'))).toBe(
        "Share of the service's requests that fail, from 0.05 to 0.9.",
      );
      await fill('#fault-target', 'web');

      await fill('#fault-type', 'cache_outage');
      expect(find<HTMLSelectElement>('#fault-target').value).toBe('redis');
      expect(page.querySelector('#fault-error_rate')).toBeNull();

      await fill('#fault-type', 'bad_flag');
      expect(find<HTMLSelectElement>('#fault-target').value).toBe('');
      expect(options('#fault-flag')).toContain('one_click_checkout');
    });

    it('checks every field before sending anything', async () => {
      await open();
      await press('Inject fault');
      expect(clean(find('#fault-type-error'))).toBe('Pick a fault.');
      expect(document.activeElement?.id).toBe('fault-type');
      await fill('#fault-type', 'bad_deploy');
      await fill('#fault-version', '2.4');
      await fill('#fault-error_rate', '');
      await fill('#fault-delay', '1.5');
      await press('Inject fault');
      expect(clean(find('#fault-target-error'))).toBe('Pick a target.');
      expect(clean(find('#fault-version-error'))).toBe('Write it like v1.2.3, or leave it empty.');
      expect(clean(find('#fault-error_rate-error'))).toBe('Enter a number from 0.05 to 0.9.');
      expect(clean(find('#fault-delay-error'))).toBe('Enter a whole number from 0 to 120.');
      expect(document.activeElement?.id).toBe('fault-target');
      expect(api.injectFault).not.toHaveBeenCalled();
    });

    it('sends typed values and says when the fault starts', async () => {
      await open();
      await fill('#fault-type', 'bad_deploy');
      await fill('#fault-target', 'checkout');
      await fill('#fault-error_rate', '0.4');
      await fill('#fault-delay', '2');
      api.injectFault.mockResolvedValue(ALERTING_STATE);
      await press('Inject fault');
      expect(api.injectFault).toHaveBeenCalledWith({
        type: 'bad_deploy',
        target: 'checkout',
        params: { error_rate: 0.4 },
        delay_ticks: 2,
      });
      expect(clean(find('app-fault-form'))).toContain(
        'Bad deploy on checkout starts at 09:38. Advance the time to see it.',
      );
    });

    it("shows the server's errors on their fields and keeps the others", async () => {
      await open();
      await fill('#fault-type', 'bad_flag');
      await fill('#fault-target', 'checkout');
      await fill('#fault-flag', 'new_pricing_engine');
      api.injectFault.mockRejectedValueOnce(
        problem({
          status: 422,
          code: 'validation_error',
          message: 'Some values are not valid.',
          fields: { 'params.flag': 'Must be a feature flag of the target service.', seed: 'Odd.' },
        }),
      );
      await press('Inject fault');
      expect(clean(find('#fault-flag-error'))).toBe(
        'Must be a feature flag of the target service.',
      );
      expect(document.activeElement?.id).toBe('fault-flag');
      expect(clean(find('app-fault-form [role="alert"]'))).toContain('seed: Odd.');
      await fill('#fault-flag', '');
      expect(page.querySelector('#fault-flag-error')).toBeNull();

      api.injectFault.mockRejectedValueOnce(
        problem({ status: 422, code: 'validation_error', message: 'The shop refused this fault.' }),
      );
      await press('Inject fault');
      expect(clean(find('app-fault-form [role="alert"]'))).toContain(
        'The shop refused this fault.',
      );
    });
  });
});
