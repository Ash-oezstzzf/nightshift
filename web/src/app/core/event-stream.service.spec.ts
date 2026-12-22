import { TestBed } from '@angular/core/testing';
import { FakeEventSource } from '../../testing/fake-event-source';
import { ERROR, RESOLVED } from '../../testing/fixtures';
import { ApiClient } from './api-client';
import { ApiProblem } from './api-problem';
import { ConnectionService } from './connection.service';
import {
  EVENT_SOURCE_FACTORY,
  type EventStream,
  EventStreamService,
  STREAM_RETRY_MS,
} from './event-stream.service';

describe('EventStreamService', () => {
  const incident = vi.fn();
  let stream: EventStream;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('EventSource', FakeEventSource);
    FakeEventSource.instances = [];
    incident.mockReset().mockResolvedValue({});
    TestBed.configureTestingModule({
      providers: [
        {
          provide: ApiClient,
          useValue: { incident, eventsUrl: (id: string) => `/api/v1/incidents/${id}/events` },
        },
        { provide: EVENT_SOURCE_FACTORY, useValue: (url: string) => new FakeEventSource(url) },
      ],
    });
    stream = TestBed.inject(EventStreamService).open('inc-1');
  });
  afterEach(() => {
    stream.close();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  const { events } = RESOLVED;

  it('collects events in order and closes when the incident closes', () => {
    const source = FakeEventSource.last;
    expect(source.url).toBe('/api/v1/incidents/inc-1/events');
    expect(stream.status()).toBe('connecting');
    source.connected();
    expect(stream.status()).toBe('open');
    events.forEach((event) => source.send(event));
    expect(stream.events()).toEqual(events);
    expect(stream.status()).toBe('closed');
    expect(source.readyState).toBe(2);
  });

  it('skips repeats and what it cannot read', () => {
    const source = FakeEventSource.last;
    const [first, second] = events;
    if (!first || !second) throw new Error('fixture');
    [first, second, first, second].forEach((event) => source.send(event));
    source.sendRaw('step.started', 'not json');
    source.sendRaw('step.started', '{"type":"step.started","seq":"9"}');
    expect(stream.events()).toHaveLength(2);
  });

  it('tells our "error" event from a lost connection', () => {
    const source = FakeEventSource.last;
    source.connected();
    ERROR.events.forEach((event) => source.send(event));
    expect(stream.events().some((event) => event.type === 'error')).toBe(true);
    expect(stream.status()).toBe('closed');
    expect(incident).not.toHaveBeenCalled();
  });

  it('leaves a dropped connection to the browser', () => {
    const report = vi.spyOn(TestBed.inject(ConnectionService), 'reportFailure');
    const source = FakeEventSource.last;
    source.connected();
    source.fail(false);
    expect(report).toHaveBeenCalledOnce();
    expect(stream.status()).toBe('reconnecting');
    expect(FakeEventSource.instances).toHaveLength(1);
    source.connected();
    expect(stream.status()).toBe('open');
  });

  it('opens a new connection when the browser gave up, without repeating events', async () => {
    const source = FakeEventSource.last;
    events.slice(0, 3).forEach((event) => source.send(event));
    source.fail(true);
    await vi.advanceTimersByTimeAsync(STREAM_RETRY_MS[0]);
    expect(FakeEventSource.instances).toHaveLength(2);
    events.slice(0, 5).forEach((event) => FakeEventSource.last.send(event));
    source.send(events[5] ?? events[0]!); // the old connection is ignored
    expect(stream.events().map((event) => event.seq)).toEqual([0, 1, 2, 3, 4]);
  });

  it('gives up at once when asking again cannot help, and can be retried', async () => {
    incident.mockRejectedValue(new ApiProblem({ status: 404, code: 'not_found', message: 'No.' }));
    FakeEventSource.last.fail(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(stream.status()).toBe('failed');
    expect(stream.problem()?.code).toBe('not_found');
    stream.retry();
    expect(stream.status()).toBe('connecting');
    expect(stream.problem()).toBeNull();
    expect(FakeEventSource.instances).toHaveLength(2);
  });

  it('gives up after the last retry', async () => {
    incident.mockRejectedValue(new ApiProblem({ status: 0, code: 'offline', message: '' }));
    for (const wait of STREAM_RETRY_MS) {
      FakeEventSource.last.fail(true);
      await vi.advanceTimersByTimeAsync(wait);
    }
    FakeEventSource.last.fail(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(stream.status()).toBe('failed');
    expect(FakeEventSource.instances).toHaveLength(STREAM_RETRY_MS.length + 1);
  });
});
