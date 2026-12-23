import { type BrowserContext, type Page, expect, test as base } from '@playwright/test';
import type { Role } from '../../src/app/core/api-types';
import { SAMPLE_REPLAYS } from '../../src/testing/fixtures';
import type { TestServer } from './servers.mjs';

/** The mock's own test password (scripts/mock-api.mjs). */
export const PASSWORD = 'mock-password-123';

export interface MockSettings {
  state?: string;
  outcome?: string;
  speed?: number | 'instant';
  /** Where new runs stop, for example "step.finished#3". */
  hold?: string | null;
  resume?: boolean;
  /** Cuts every open event stream once. */
  drop?: boolean;
  reset?: boolean;
}

/** The mock API of this worker. Every test starts from a reset one. */
export class Mock {
  constructor(readonly url: string) {}

  async set(settings: MockSettings): Promise<void> {
    const answer = await fetch(`${this.url}/__mock/state`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settings),
    });
    if (!answer.ok) throw new Error(`The mock refused ${JSON.stringify(settings)}`);
  }
}

interface Expected {
  url: RegExp;
  /** The HTTP status, or "failed" for a request without an answer. */
  status: number | 'failed';
}

/**
 * Watches a whole browser context. A test fails on any console error or warning, page error, policy
 * violation or failed request that it did not announce with {@link expectFailure}.
 */
export class Gate {
  readonly requests: string[] = [];
  private readonly problems: string[] = [];
  private readonly expected: Expected[] = [];
  /** Browser lines about failed requests; the requests themselves are judged at the end. */
  private readonly failedLoads: string[] = [];
  private readonly failures: { url: string; status: number | 'failed'; why: string }[] = [];

  expectFailure(url: RegExp, status: number | 'failed'): void {
    this.expected.push({ url, status });
  }

  async watch(context: BrowserContext): Promise<void> {
    await context.exposeBinding('__violation', (_source, text: string) => {
      this.problems.push(`Policy violation: ${text}`);
    });
    await context.addInitScript(() => {
      document.addEventListener('securitypolicyviolation', (event) => {
        const report = (window as unknown as { __violation: (text: string) => void }).__violation;
        report(`${event.violatedDirective} blocked ${event.blockedURI} in ${event.sourceFile}`);
      });
    });
    context.on('console', (message) => {
      if (!['error', 'warning'].includes(message.type())) return;
      const text = message.text();
      if (text.startsWith('Failed to load resource')) this.failedLoads.push(message.location().url);
      else this.problems.push(`Console ${message.type()}: ${text}`);
    });
    context.on('weberror', (error) => {
      this.problems.push(`Page error: ${error.error().stack ?? error.error().message}`);
    });
    context.on('request', (request) => this.requests.push(request.url()));
    context.on('response', (response) => {
      if (response.status() < 400) return;
      const status = response.status();
      this.failures.push({ url: response.url(), status, why: `answered ${status}` });
    });
    context.on('requestfailed', (request) => {
      const why = request.failure()?.errorText ?? 'failed';
      // Leaving a page ends its event stream and its unfinished requests: the browser calls that aborted.
      if (why === 'net::ERR_ABORTED') return;
      this.failures.push({ url: request.url(), status: 'failed', why });
    });
  }

  check(): void {
    const announced = (failure: { url: string; status: number | 'failed' }): boolean =>
      this.expected.some((e) => e.url.test(failure.url) && e.status === failure.status);
    const unexpected = this.failures.filter((failure) => !announced(failure));
    const unexplained = this.failedLoads.filter(
      (url) => !this.expected.some((e) => e.url.test(url)),
    );
    expect(
      [
        ...this.problems,
        ...unexpected.map((failure) => `Request ${failure.why}: ${failure.url}`),
        ...unexplained.map((url) => `Failed to load: ${url}`),
      ],
      'no console errors, page errors, policy violations or unexpected failed requests',
    ).toEqual([]);
  }
}

/** Collects layout shifts that no click or key press caused, the way browsers count them. */
async function watchShifts(context: BrowserContext): Promise<void> {
  await context.addInitScript(() => {
    interface Shift extends PerformanceEntry {
      value: number;
      hadRecentInput: boolean;
      sources: { node: Node | null; previousRect: DOMRect; currentRect: DOMRect }[];
    }
    const shifts: { value: number; what: string }[] = [];
    (window as unknown as { __shifts: typeof shifts }).__shifts = shifts;
    const name = (node: Node | null): string => {
      const element = node instanceof Element ? node : node?.parentElement;
      return element ? `${element.localName}.${[...element.classList].join('.')}` : 'gone';
    };
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as Shift[]) {
        if (entry.hadRecentInput) continue;
        const what = entry.sources
          .map((s) => `${name(s.node)} ${s.previousRect.y} to ${s.currentRect.y}`)
          .join(', ');
        shifts.push({ value: entry.value, what });
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });
}

/** A role, or the approver whose password is temporary. */
export type User = Role | 'nia';

export interface App {
  page: Page;
  mock: Mock;
  gate: Gate;
  /** Signs in through the API, so that a test can start on the page it is about. */
  signIn(user: User): Promise<void>;
  /** Signs in, opens the address and waits for the page to be complete. */
  open(path: string, user?: User): Promise<void>;
}

export async function loaded(page: Page): Promise<void> {
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.locator('.skeleton__block')).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
}

/** Serves the hand-made sample runs, so that the views under test do not depend on the recorded ones. */
async function serveSamples(context: BrowserContext): Promise<void> {
  for (const replay of SAMPLE_REPLAYS)
    await context.route(`**/replays/${replay.id}.json`, (route) => route.fulfill({ json: replay }));
}

export const test = base.extend<
  { mock: Mock; gate: Gate; app: App },
  { mockServer: TestServer; pagesServer: TestServer }
>({
  mockServer: [
    // eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from the pattern
    async ({}, use) => {
      const { startMock } = await import('./servers.mjs');
      const server = await startMock();
      await use(server);
      server.stop();
    },
    { scope: 'worker' },
  ],
  pagesServer: [
    // eslint-disable-next-line no-empty-pattern -- as above
    async ({}, use) => {
      const { startPages } = await import('./servers.mjs');
      const server = await startPages();
      await use(server);
      server.stop();
    },
    { scope: 'worker' },
  ],
  mock: async ({ mockServer }, use) => {
    const mock = new Mock(mockServer.url);
    await mock.set({ reset: true, speed: 40 });
    await use(mock);
  },
  gate: [
    async ({ context }, use) => {
      const gate = new Gate();
      await gate.watch(context);
      await watchShifts(context);
      await serveSamples(context);
      await use(gate);
      gate.check();
    },
    { auto: true },
  ],
  // Through `mock`, so that every test starts from a reset one, also those that never touch it.
  baseURL: async ({ mock }, use) => use(mock.url),
  app: async ({ page, mock, gate }, use) => {
    const signIn = async (user: User): Promise<void> => {
      const answer = await page.request.post('/api/v1/auth/login', {
        data: { username: user, password: PASSWORD },
      });
      expect(answer.ok()).toBe(true);
    };
    await use({
      page,
      mock,
      gate,
      signIn,
      open: async (path, user) => {
        if (user) await signIn(user);
        await page.goto(path);
        await loaded(page);
      },
    });
  },
});

export { expect };
