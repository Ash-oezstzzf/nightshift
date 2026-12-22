import { Injector, runInInjectionContext, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { FakeEventSource } from '../../testing/fake-event-source';
import { RESOLVED, SAMPLE_REPLAYS, eventsUntil, recordOf } from '../../testing/fixtures';
import { ApiClient } from './api-client';
import { ApiProblem } from './api-problem';
import type { ReplayFile } from './api-types';
import { EVENT_SOURCE_FACTORY } from './event-stream.service';
import { type IncidentSource, IncidentSources, REPLAY_REJECTED } from './incident-source';
import { ownedSource } from './owned-source';
import { ReplayService } from './replay.service';

const waiting = eventsUntil(RESOLVED, 'approval.requested');
const hash = recordOf(RESOLVED).proposal_sha256;

describe('IncidentSources', () => {
  const api = {
    incident: vi.fn(),
    approve: vi.fn(),
    reject: vi.fn(),
    eventsUrl: (id: string) => `/api/v1/incidents/${id}/events`,
  };
  const load = vi.fn<(id: string) => Promise<ReplayFile>>();
  let sources: IncidentSources;
  let opened: IncidentSource[];

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse(RESOLVED.openedAt));
    vi.stubGlobal('EventSource', FakeEventSource);
    opened = [];
    api.incident.mockReset().mockResolvedValue(recordOf(RESOLVED, waiting));
    api.approve.mockReset().mockResolvedValue(recordOf(RESOLVED));
    api.reject.mockReset();
    load.mockReset().mockResolvedValue(SAMPLE_REPLAYS[0]!);
    TestBed.configureTestingModule({
      providers: [
        { provide: ApiClient, useValue: api },
        { provide: ReplayService, useValue: { load } },
        { provide: EVENT_SOURCE_FACTORY, useValue: (url: string) => new FakeEventSource(url) },
      ],
    });
    sources = TestBed.inject(IncidentSources);
  });
  afterEach(() => {
    opened.forEach((source) => source.close());
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  const keep = (source: IncidentSource): IncidentSource => {
    opened.push(source);
    return source;
  };
  const flush = () => vi.advanceTimersByTimeAsync(0);

  describe('live', () => {
    it('follows the events and quotes the proposal it shows', async () => {
      const source = keep(sources.live(RESOLVED.id));
      await flush();
      expect(source.status()).toBeNull();
      expect((await source.approve()).ok).toBe(false);
      expect(api.approve).not.toHaveBeenCalled();

      waiting.forEach((event) => FakeEventSource.last.send(event));
      expect(source.status()).toBe('awaiting_approval');
      expect(source.title()).toBe('checkout: error rate high');
      expect(source.progress().steps).toHaveLength(6);
      expect(source.evidence('trace:t94:1')).toMatchObject({ slowest_service: 'checkout' });
      expect(source.evidence('trace:t1:1')).toBeNull();

      expect(await source.approve('  looks right ')).toEqual({ ok: true, decision: 'approved' });
      expect(api.approve).toHaveBeenCalledWith(RESOLVED.id, {
        proposal_sha256: hash,
        note: 'looks right',
      });
      expect(source.record()?.status).toBe('resolved');
    });

    it('returns a refused decision instead of throwing it', async () => {
      const problem = new ApiProblem({ status: 409, code: 'stale_proposal', message: '' });
      api.reject.mockRejectedValue(problem);
      const source = keep(sources.live(RESOLVED.id));
      waiting.forEach((event) => FakeEventSource.last.send(event));
      expect(await source.reject(' ')).toEqual({ ok: false, problem });
      expect(api.reject).toHaveBeenCalledWith(RESOLVED.id, { proposal_sha256: hash });
    });

    it('keeps the elapsed time moving until the incident closes', async () => {
      const source = keep(sources.live(RESOLVED.id));
      waiting.forEach((event) => FakeEventSource.last.send(event));
      await vi.advanceTimersByTimeAsync(120_000);
      expect(source.elapsedMs()).toBe(120_000);
      RESOLVED.events.forEach((event) => FakeEventSource.last.send(event));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(source.elapsedMs()).toBe(RESOLVED.events.at(-1)?.at_ms);
      expect(source.connection()).toBe('closed');
    });
  });

  describe('replay', () => {
    it('has the same face as live and continues after an approval', async () => {
      const source = keep(sources.replay('sample-checkout-deploy'));
      expect(source.connection()).toBe('connecting');
      await flush();
      expect(source.connection()).toBe('open');
      expect(source.title()).toBe(RESOLVED.title);
      expect(source.replay?.shop()?.tick).toBe(95);
      source.replay?.setSpeed('instant');
      expect(source.status()).toBe('awaiting_approval');
      expect(source.evidence('trace:t94:1')).toMatchObject({ slowest_service: 'checkout' });
      expect(source.evidence('constructor')).toBeNull();

      expect(await source.approve()).toEqual({ ok: true, decision: 'approved' });
      expect(source.status()).toBe('resolved');
      expect(source.connection()).toBe('closed');
      expect(source.replay?.shop()?.tick).toBe(105);
      expect((await source.approve()).ok).toBe(false);
    });

    it('ends with a note after a rejection', async () => {
      const source = keep(sources.replay('sample-checkout-deploy', { autoplay: false }));
      await flush();
      expect(source.replay?.state()).toBe('paused');
      source.replay?.setSpeed('instant');
      source.replay?.play();
      expect(source.replay?.endNote()).toBeNull();
      expect(await source.reject()).toEqual({ ok: true, decision: 'rejected' });
      expect(source.status()).toBe('rejected');
      expect(source.replay?.endNote()).toBe(REPLAY_REJECTED);
      source.replay?.restart();
      expect(source.replay?.endNote()).toBeNull();
    });

    it('says why a recording is not there, and tries again', async () => {
      load.mockRejectedValueOnce(new ApiProblem({ status: 404, code: 'not_found', message: '' }));
      const source = keep(sources.replay('nope'));
      await flush();
      expect(source.connection()).toBe('failed');
      expect(source.problem()?.code).toBe('not_found');
      source.retry();
      await flush();
      expect(source.connection()).toBe('open');
    });
  });

  it('ownedSource swaps the source with the ID and closes the old one', () => {
    const id = signal('a');
    const closed: string[] = [];
    const injector = Injector.create({ providers: [], parent: TestBed.inject(Injector) });
    const source = runInInjectionContext(injector, () =>
      ownedSource(id, (key) => {
        const live = keep(sources.live(key));
        return Object.assign(live, { close: () => closed.push(key) });
      }),
    );
    expect(source().id).toBe('a');
    expect(source()).toBe(source());
    id.set('b');
    expect(source().id).toBe('b');
    expect(closed).toEqual(['a']);
    injector.destroy();
    expect(closed).toEqual(['a', 'b']);
  });
});
