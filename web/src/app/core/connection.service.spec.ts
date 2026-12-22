import { TestBed } from '@angular/core/testing';
import { NOT_READY, READY, READY_MODEL_MISSING } from '../../testing/fixtures';
import { ApiClient } from './api-client';
import { ApiProblem } from './api-problem';
import type { ReadyStatus } from './api-types';
import { BACKOFF_MS, ConnectionService, POLL_MS } from './connection.service';

const offline = new ApiProblem({ status: 0, code: 'offline', message: '' });

describe('ConnectionService', () => {
  const health = vi.fn();
  const ready = vi.fn<() => Promise<ReadyStatus>>();
  let service: ConnectionService;

  beforeEach(() => {
    vi.useFakeTimers();
    health.mockReset().mockResolvedValue({ status: 'ok' });
    ready.mockReset().mockResolvedValue(READY);
    TestBed.configureTestingModule({
      providers: [{ provide: ApiClient, useValue: { health, ready } }],
    });
    service = TestBed.inject(ConnectionService);
  });
  afterEach(() => {
    service.stop();
    vi.useRealTimers();
  });

  const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);

  it('checks at once and then at an even pace', async () => {
    expect(service.server()).toBe('unknown');
    service.start();
    service.start();
    await tick();
    expect(service.server()).toBe('online');
    expect(service.modelMissing()).toBe(false);
    expect(health).toHaveBeenCalledTimes(1);
    await tick(POLL_MS);
    expect(health).toHaveBeenCalledTimes(2);
  });

  it('waits longer after each failure, up to a limit', async () => {
    health.mockRejectedValue(offline);
    service.start();
    await tick();
    expect(service.offline()).toBe(true);
    let calls = 1;
    for (const wait of [...BACKOFF_MS, BACKOFF_MS.at(-1) ?? 0]) {
      await tick(wait - 1);
      expect(health).toHaveBeenCalledTimes(calls);
      await tick(1);
      expect(health).toHaveBeenCalledTimes(++calls);
    }
  });

  it('recovers on "Try again" and goes back to the even pace', async () => {
    health.mockRejectedValue(offline);
    service.start();
    await tick();
    health.mockResolvedValue({ status: 'ok' });
    const check = service.checkNow();
    expect(service.checking()).toBe(true);
    await check;
    expect(service.offline()).toBe(false);
    expect(service.checking()).toBe(false);
    const calls = health.mock.calls.length;
    await tick(POLL_MS - 1);
    expect(health).toHaveBeenCalledTimes(calls);
  });

  it('reports a missing model and a server that is not ready', async () => {
    ready.mockResolvedValue(READY_MODEL_MISSING);
    await service.checkNow();
    expect(service.modelMissing()).toBe(true);
    ready.mockResolvedValue(NOT_READY);
    await service.checkNow();
    expect(service.modelMissing()).toBe(false);
    expect(service.notReady()).toBe(true);
  });

  it('counts an error answer as a server that is there', async () => {
    health.mockRejectedValue(new ApiProblem({ status: 500, code: 'internal', message: '' }));
    await service.checkNow();
    expect(service.server()).toBe('online');
  });

  it('looks at once when a request failed, unless it already knows', async () => {
    service.reportFailure();
    expect(health).not.toHaveBeenCalled(); // not started
    service.start();
    await tick();
    health.mockRejectedValue(offline);
    service.reportFailure();
    service.reportFailure();
    await tick();
    expect(health).toHaveBeenCalledTimes(2);
    expect(service.offline()).toBe(true);
    service.reportFailure();
    expect(health).toHaveBeenCalledTimes(2);
  });

  it('stops asking after stop()', async () => {
    service.start();
    await tick();
    service.stop();
    await tick(POLL_MS * 3);
    expect(health).toHaveBeenCalledTimes(1);
  });

  it('waits while the tab is hidden and checks when it is back', async () => {
    service.start();
    await tick();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    await tick(POLL_MS * 2);
    expect(health).toHaveBeenCalledTimes(1);
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await tick();
    expect(health).toHaveBeenCalledTimes(2);
    hidden.mockRestore();
  });
});
