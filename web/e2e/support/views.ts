import type { Locator, Page } from '@playwright/test';
import type { Role } from '../../src/app/core/api-types';
import { type App, type MockSettings, PASSWORD, expect, loaded } from './test';

/** Every view and state of the design system's catalogue, and how to get there. */
export interface View {
  name: string;
  open(app: App): Promise<void>;
}

/** The incidents the mock always has, by how they ended. */
export const INCIDENTS = {
  resolved: 'inc-a10000000001',
  unresolved: 'inc-a20000000002',
  rejected: 'inc-a30000000003',
  noIncident: 'inc-a40000000004',
  invalid: 'inc-a50000000005',
  error: 'inc-a60000000006',
  injection: 'inc-a70000000007',
  longText: 'inc-a80000000008',
  manySteps: 'inc-a90000000009',
} as const;

export const button = (page: Page, name: string | RegExp): Locator =>
  page.getByRole('button', { name, exact: typeof name === 'string' });

/** Starts a run through the API and answers its ID. */
export async function startRun(app: App, role: Role, settings: MockSettings): Promise<string> {
  const { page, mock } = app;
  await mock.set({ speed: 'instant', ...settings });
  const login = await page.request.post('/api/v1/auth/login', {
    data: { username: role, password: PASSWORD },
  });
  const { csrf_token } = (await login.json()) as { csrf_token: string };
  const started = await page.request.post('/api/v1/incidents', {
    data: { note: 'Checkout looks slow.' },
    headers: { 'X-CSRF-Token': csrf_token },
  });
  expect(started.status()).toBe(202);
  return ((await started.json()) as { incident_id: string }).incident_id;
}

const dashboard =
  (state: string, role: Role = 'approver') =>
  async (app: App): Promise<void> => {
    await app.mock.set({ state });
    await app.open('/', role);
    await expect(app.page.locator('.shop:not([aria-hidden])')).toBeVisible();
  };

const incident =
  (id: string, role: Role = 'approver') =>
  async (app: App): Promise<void> => {
    await app.open(`/incidents/${id}`, role);
    await expect(app.page.locator('.watch')).toBeVisible();
  };

/** A run that stopped where `hold` says. */
const heldRun =
  (hold: string, text: string) =>
  async (app: App): Promise<void> => {
    const id = await startRun(app, 'approver', { hold });
    await app.open(`/incidents/${id}`);
    await expect(app.page.locator('.watch').getByText(text)).toBeVisible();
  };

/** A run that waits for approval, then gets approved and stops again where `hold` says. */
const heldFix =
  (hold: string, text: string) =>
  async (app: App): Promise<void> => {
    const id = await startRun(app, 'approver', { hold: null });
    await app.open(`/incidents/${id}`);
    await app.mock.set({ hold });
    await button(app.page, 'Approve rollback').click();
    await app.page.getByRole('dialog').getByRole('button', { name: 'Approve rollback' }).click();
    await expect(app.page.locator('.watch').getByText(text)).toBeVisible();
  };

/** A password the mock accepts. */
export const NEW_PASSWORD = 'quiet-harbour-lantern';

/** Fills in the password form and sends it. */
export async function fillPassword(
  page: Page,
  current: string,
  next: string,
  again = next,
): Promise<void> {
  await page.getByLabel('Current password', { exact: true }).fill(current);
  await page.getByLabel('New password', { exact: true }).fill(next);
  await page.getByLabel('New password again', { exact: true }).fill(again);
  await button(page, 'Change password').click();
}

const pickFault = async (page: Page, fault: string): Promise<void> => {
  await page.getByLabel('Fault', { exact: true }).selectOption({ label: fault });
};

/** Leaves requests to these addresses without an answer, so that a loading state stays. */
const neverAnswer = (page: Page, url: string): Promise<unknown> => page.route(url, () => undefined);

export const replayTo =
  (id: string, speed: '1x' | '4x' = '4x') =>
  async (app: App): Promise<void> => {
    await app.open(`/replays/${id}`);
    await app.page.getByRole('radio', { name: speed }).check({ force: true });
  };

export const VIEWS: readonly View[] = [
  // ---- Sign-in
  { name: 'sign-in', open: (app) => app.open('/sign-in') },
  {
    name: 'sign-in-empty',
    open: async (app) => {
      await app.open('/sign-in');
      await button(app.page, 'Sign in').click();
      await expect(app.page.getByText('Enter your username.')).toBeVisible();
    },
  },
  {
    name: 'sign-in-refused',
    open: async (app) => {
      app.gate.expectFailure(/auth\/login$/, 401);
      await app.open('/sign-in');
      await app.page.getByLabel('Username').fill('ash');
      await app.page.getByLabel('Password', { exact: true }).fill('not-the-password');
      await button(app.page, 'Sign in').click();
      await expect(app.page.getByRole('alert')).toBeVisible();
    },
  },
  {
    name: 'sign-in-session-ended',
    open: async (app) => {
      app.gate.expectFailure(/api\/v1/, 401);
      await app.open(`/incidents/${INCIDENTS.resolved}`, 'approver');
      await app.mock.set({ state: 'session-expired' });
      await app.page.getByRole('link', { name: 'Shop' }).click();
      await expect(app.page.getByText('Your session ended. Sign in again.')).toBeVisible();
    },
  },
  {
    name: 'sign-in-offline',
    open: async (app) => {
      app.gate.expectFailure(/api\/v1/, 'failed');
      await app.mock.set({ state: 'offline' });
      await app.open('/sign-in');
      await expect(app.page.getByText("Can't reach the Nightshift server")).toBeVisible();
    },
  },
  // ---- Password
  {
    name: 'password',
    open: async (app) => {
      await app.open('/', 'nia');
      await expect(app.page.getByText('Your password is temporary.')).toBeVisible();
    },
  },
  { name: 'password-signed-in', open: (app) => app.open('/password', 'viewer') },
  {
    name: 'password-invalid',
    open: async (app) => {
      await app.open('/password', 'nia');
      await fillPassword(app.page, '', 'too-short', 'something-else');
      await expect(app.page.getByText('Enter your current password.')).toBeVisible();
    },
  },
  {
    name: 'password-refused',
    open: async (app) => {
      app.gate.expectFailure(/auth\/password$/, 422);
      await app.open('/password', 'nia');
      await fillPassword(app.page, PASSWORD, 'password-1234567');
      await expect(app.page.getByText('too easy to guess.')).toHaveCount(2);
    },
  },
  {
    name: 'password-limited',
    open: async (app) => {
      app.gate.expectFailure(/auth\/password$/, 429);
      await app.open('/password', 'viewer');
      await app.mock.set({ state: 'rate-limited' });
      await fillPassword(app.page, PASSWORD, NEW_PASSWORD);
      await expect(app.page.getByRole('alert')).toBeVisible();
    },
  },
  {
    name: 'password-changed',
    open: async (app) => {
      await app.open('/password', 'operator');
      await fillPassword(app.page, PASSWORD, NEW_PASSWORD);
      await expect(app.page.locator('.sign-in__done')).toBeVisible();
    },
  },
  // ---- Dashboard
  {
    name: 'dashboard-loading',
    open: async (app) => {
      await app.signIn('approver');
      await neverAnswer(app.page, '**/api/v1/state');
      await app.page.goto('/');
      await expect(app.page.getByText('Loading the shop')).toBeAttached();
    },
  },
  { name: 'dashboard-healthy', open: dashboard('healthy') },
  { name: 'dashboard-alerting', open: dashboard('alerting') },
  { name: 'dashboard-many-alerts', open: dashboard('many-alerts') },
  { name: 'dashboard-empty', open: dashboard('empty') },
  { name: 'dashboard-viewer', open: dashboard('alerting', 'viewer') },
  { name: 'dashboard-operator', open: dashboard('alerting', 'operator') },
  {
    name: 'dashboard-model-missing',
    open: async (app) => {
      await dashboard('offline-model')(app);
      await expect(app.page.getByText("The model isn't available. Start Ollama")).toBeVisible();
    },
  },
  {
    name: 'dashboard-not-ready',
    open: async (app) => {
      app.gate.expectFailure(/\/ready$/, 503);
      await dashboard('not-ready')(app);
      await expect(app.page.getByText('one of its checks failed')).toBeVisible();
    },
  },
  {
    name: 'dashboard-offline',
    open: async (app) => {
      app.gate.expectFailure(/api\/v1/, 'failed');
      await dashboard('alerting')(app);
      await app.mock.set({ state: 'offline' });
      await button(app.page, 'Advance 1 minute').click();
      await expect(app.page.getByText("Can't reach the Nightshift server at")).toBeVisible();
    },
  },
  {
    name: 'dashboard-busy',
    open: async (app) => {
      await startRun(app, 'approver', { hold: 'step.finished#2' });
      await app.open('/');
      await expect(app.page.getByText('Open the running investigation').first()).toBeVisible();
    },
  },
  {
    name: 'dashboard-server-error',
    open: async (app) => {
      app.gate.expectFailure(/api\/v1/, 500);
      await app.signIn('approver');
      await app.page.goto('/replays');
      await loaded(app.page);
      await app.page.goto('/');
      await loaded(app.page);
      await app.page.getByRole('link', { name: 'checkout: error rate high' }).first().click();
      await expect(app.page.locator('.watch')).toBeVisible();
      await app.mock.set({ state: 'server-error' });
      await app.page.getByRole('link', { name: 'Shop' }).click();
      await expect(app.page.locator('.error-panel').first()).toBeVisible();
    },
  },
  {
    name: 'dashboard-menu',
    open: async (app) => {
      await dashboard('healthy')(app);
      const menu = button(app.page, 'Menu');
      if (await menu.isVisible()) await menu.click();
    },
  },
  {
    name: 'dashboard-service',
    open: async (app) => {
      await dashboard('alerting')(app);
      await button(app.page, 'checkout').click();
      await expect(app.page.getByRole('dialog')).toBeVisible();
    },
  },
  {
    name: 'dashboard-reset',
    open: async (app) => {
      await dashboard('alerting')(app);
      await button(app.page, 'Reset shop').click();
      await expect(app.page.getByRole('dialog')).toBeVisible();
    },
  },
  {
    name: 'fault-empty',
    open: async (app) => {
      await dashboard('healthy')(app);
      await button(app.page, 'Inject fault').click();
      await expect(app.page.getByText('Pick a fault.')).toBeVisible();
    },
  },
  {
    name: 'fault-invalid',
    open: async (app) => {
      await dashboard('healthy')(app);
      await pickFault(app.page, 'Bad deploy');
      await app.page.getByLabel('Version', { exact: true }).fill('two');
      await app.page.getByLabel('Error rate', { exact: true }).fill('4');
      await app.page.getByLabel('Delay in minutes').fill('999');
      await button(app.page, 'Inject fault').click();
      await expect(app.page.getByText('Pick a target.')).toBeVisible();
    },
  },
  {
    name: 'fault-submitting',
    open: async (app) => {
      await dashboard('healthy')(app);
      await neverAnswer(app.page, '**/api/v1/sim/faults');
      await pickFault(app.page, 'Bad deploy');
      await app.page.getByLabel('Target').selectOption('checkout');
      await button(app.page, 'Inject fault').click();
      await expect(button(app.page, 'Injecting...')).toBeVisible();
    },
  },
  // ---- Incident
  {
    name: 'incident-loading',
    open: async (app) => {
      await app.signIn('approver');
      await neverAnswer(app.page, '**/events');
      await app.page.goto(`/incidents/${INCIDENTS.resolved}`);
      await expect(app.page.getByRole('heading', { name: 'Loading the incident' })).toBeVisible();
    },
  },
  { name: 'incident-running-step', open: heldRun('step.started#3', 'Running...') },
  { name: 'incident-streaming', open: heldRun('step.finished#3', 'Choosing the next step...') },
  {
    name: 'incident-awaiting',
    open: async (app) => {
      const id = await startRun(app, 'approver', {});
      await app.open(`/incidents/${id}`);
      await expect(button(app.page, 'Approve rollback')).toBeVisible();
    },
  },
  { name: 'incident-awaiting-injection', open: incident(INCIDENTS.injection) },
  { name: 'incident-awaiting-viewer', open: incident(INCIDENTS.injection, 'viewer') },
  {
    name: 'incident-confirm',
    open: async (app) => {
      await incident(INCIDENTS.injection)(app);
      await button(app.page, 'Approve flag change').click();
      await expect(app.page.getByRole('dialog')).toBeVisible();
    },
  },
  {
    name: 'incident-confirm-error',
    open: async (app) => {
      await incident(INCIDENTS.injection)(app);
      await button(app.page, 'Reject fix').click();
      await app.page.getByLabel('Note (optional)').fill('x'.repeat(501));
      await app.page.getByRole('dialog').getByRole('button', { name: 'Reject fix' }).click();
      await expect(app.page.getByText('Keep it to 500 characters.')).toBeVisible();
    },
  },
  {
    name: 'incident-stale',
    open: async (app) => {
      app.gate.expectFailure(/approve$/, 409);
      await incident(INCIDENTS.injection)(app);
      await app.mock.set({ state: 'stale-proposal' });
      await button(app.page, 'Approve flag change').click();
      await app.page
        .getByRole('dialog')
        .getByRole('button', { name: 'Approve flag change' })
        .click();
      await expect(button(app.page, 'Reload the incident')).toBeVisible();
    },
  },
  { name: 'incident-fixing', open: heldFix('approval.decided', 'Applying the fix...') },
  {
    name: 'incident-verifying',
    open: heldFix('fix.applied', 'Checking whether the shop recovered...'),
  },
  { name: 'incident-resolved', open: incident(INCIDENTS.resolved) },
  { name: 'incident-unresolved', open: incident(INCIDENTS.unresolved) },
  { name: 'incident-rejected', open: incident(INCIDENTS.rejected) },
  { name: 'incident-none-found', open: incident(INCIDENTS.noIncident) },
  { name: 'incident-invalid', open: incident(INCIDENTS.invalid) },
  { name: 'incident-error', open: incident(INCIDENTS.error) },
  { name: 'incident-long-text', open: incident(INCIDENTS.longText) },
  { name: 'incident-many-steps', open: incident(INCIDENTS.manySteps) },
  {
    name: 'incident-not-found',
    open: async (app) => {
      app.gate.expectFailure(/incidents\/inc-000000000000/, 404);
      await app.open('/incidents/inc-000000000000', 'viewer');
      await expect(app.page.getByRole('heading', { name: 'Incident not found' })).toBeVisible();
    },
  },
  {
    name: 'evidence',
    open: async (app) => {
      await incident(INCIDENTS.injection)(app);
      await button(app.page, /log:payments:t100:4/)
        .first()
        .click();
      await expect(app.page.getByRole('dialog')).toBeVisible();
    },
  },
  {
    name: 'evidence-long',
    open: async (app) => {
      await incident(INCIDENTS.longText)(app);
      await button(app.page, /log:orders-worker:t99:0/)
        .first()
        .click();
      await expect(app.page.getByRole('dialog')).toBeVisible();
    },
  },
  // ---- Replay
  { name: 'replay-list', open: (app) => app.open('/replays') },
  {
    name: 'replay-list-loading',
    open: async (app) => {
      await neverAnswer(app.page, '**/replays/index.json');
      await app.page.goto('/replays');
      await expect(app.page.getByText('Loading the recorded runs')).toBeAttached();
    },
  },
  {
    name: 'replay-list-empty',
    open: async (app) => {
      await app.page.route('**/replays/index.json', (route) => route.fulfill({ json: [] }));
      await app.open('/replays');
      await expect(app.page.getByText('No recorded runs yet.')).toBeVisible();
    },
  },
  {
    name: 'replay-list-error',
    open: async (app) => {
      app.gate.expectFailure(/replays\/index\.json/, 'failed');
      await app.page.route('**/replays/index.json', (route) => route.abort('connectionrefused'));
      await app.open('/replays');
      await expect(app.page.locator('.error-panel')).toBeVisible();
    },
  },
  {
    name: 'replay-playing',
    open: async (app) => {
      await replayTo('sample-checkout-deploy')(app);
      await expect(app.page.locator('.entry__marker--step')).toHaveCount(3);
    },
  },
  {
    name: 'replay-awaiting',
    open: async (app) => {
      await app.page.clock.install();
      await app.open('/replays/sample-checkout-deploy');
      await app.page.clock.runFor(120_000);
      await expect(button(app.page, 'Approve rollback')).toBeVisible();
    },
  },
  {
    name: 'replay-rejected',
    open: async (app) => {
      await app.page.clock.install();
      await app.open('/replays/sample-payment-injection');
      await app.page.clock.runFor(120_000);
      await button(app.page, 'Reject fix').click();
      await app.page.getByRole('dialog').getByRole('button', { name: 'Reject fix' }).click();
      await expect(app.page.getByText('Ended with your rejection.')).toBeVisible();
      await app.page.clock.runFor(2_000);
    },
  },
  {
    name: 'replay-ended',
    open: async (app) => {
      await app.page.clock.install();
      await app.open('/replays/sample-cache-outage');
      await app.page.clock.runFor(600_000);
      await button(app.page, /^Approve/).click();
      await app.page
        .getByRole('dialog')
        .getByRole('button', { name: /^Approve/ })
        .click();
      await app.page.clock.runFor(120_000);
      await expect(app.page.getByText('The run ended.')).toBeVisible();
    },
  },
  {
    name: 'replay-broken',
    open: async (app) => {
      await app.page.route('**/replays/sample-no-incident.json', (route) =>
        route.fulfill({ json: { format: 'something-else' } }),
      );
      await app.open('/replays/sample-no-incident');
      await expect(app.page.locator('.error-panel')).toBeVisible();
    },
  },
  {
    name: 'replay-not-found',
    open: async (app) => {
      app.gate.expectFailure(/replays\/nothing-here\.json/, 404);
      await app.open('/replays/nothing-here');
      await expect(app.page.locator('.error-panel')).toBeVisible();
    },
  },
  { name: 'not-found', open: (app) => app.open('/nothing-here') },
];
