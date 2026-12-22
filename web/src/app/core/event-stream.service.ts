import { Injectable, InjectionToken, type Signal, inject, signal } from '@angular/core';
import { ApiClient, toProblem } from './api-client';
import type { ApiProblem, ProblemCode } from './api-problem';
import type { IncidentEvent } from './api-types';
import { ConnectionService } from './connection.service';
import { EVENT_TYPES, parseEvent } from './event-parse';

/**
 * `reconnecting`: the connection dropped and is being restored. `closed`: the incident is over (or the
 * page closed the stream). `failed`: gave up; `problem` says why.
 */
export type StreamStatus = 'connecting' | 'open' | 'reconnecting' | 'closed' | 'failed';

export interface EventStream {
  /** In order of `seq`, without duplicates. */
  readonly events: Signal<readonly IncidentEvent[]>;
  readonly status: Signal<StreamStatus>;
  readonly problem: Signal<ApiProblem | null>;
  /** Tries again after `failed`. */
  retry(): void;
  close(): void;
}

export type EventSourceFactory = (url: string) => EventSource;

export const EVENT_SOURCE_FACTORY = new InjectionToken<EventSourceFactory>('EVENT_SOURCE_FACTORY', {
  factory: () => (url) => new EventSource(url, { withCredentials: true }),
});

/** Waits before opening a new connection when the browser gave up on the old one. */
export const STREAM_RETRY_MS: readonly number[] = [1_000, 2_000, 4_000, 8_000, 15_000];

/** Answers that will not change by asking again. */
const FINAL_CODES: readonly ProblemCode[] = [
  'unauthenticated',
  'forbidden',
  'password_change_required',
  'not_found',
  'validation_error',
];

@Injectable({ providedIn: 'root' })
export class EventStreamService {
  private readonly api = inject(ApiClient);
  private readonly connection = inject(ConnectionService);
  private readonly createSource = inject(EVENT_SOURCE_FACTORY);

  open(incidentId: string): EventStream {
    // The browser hides why a stream dropped; the connection check finds out and shows the banner.
    const onDrop = (): void => this.connection.reportFailure();
    return new IncidentEventStream(incidentId, this.api, this.createSource, onDrop);
  }
}

/**
 * A dropped connection is restored by the browser itself, which sends Last-Event-ID. After an HTTP
 * error the browser gives up without saying why, so we ask the API for the incident to learn the
 * reason and, if it can pass, open a new connection. The server then sends every event again and the
 * ones we already have are skipped by `seq`.
 */
class IncidentEventStream implements EventStream {
  private readonly list = signal<readonly IncidentEvent[]>([]);
  private readonly state = signal<StreamStatus>('connecting');
  private readonly failure = signal<ApiProblem | null>(null);
  private source: EventSource | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private attempts = 0;

  readonly events = this.list.asReadonly();
  readonly status = this.state.asReadonly();
  readonly problem = this.failure.asReadonly();

  constructor(
    private readonly incidentId: string,
    private readonly api: ApiClient,
    private readonly createSource: EventSourceFactory,
    private readonly onDrop: () => void,
  ) {
    this.connect();
  }

  retry(): void {
    if (this.state() !== 'failed') return;
    this.attempts = 0;
    this.failure.set(null);
    this.state.set('connecting');
    this.connect();
  }

  close(): void {
    this.drop();
    this.state.set('closed');
  }

  private connect(): void {
    const source = this.createSource(this.api.eventsUrl(this.incidentId));
    this.source = source;
    source.addEventListener('open', () => {
      if (source === this.source) this.state.set('open');
    });
    for (const type of EVENT_TYPES) {
      source.addEventListener(type, (message: Event) => {
        if (source !== this.source) return;
        // Our own "error" event has the same name as the browser's connection error, which has no data.
        if (message instanceof MessageEvent) this.receive(message.data);
        else if (type === 'error') this.onConnectionError(source);
      });
    }
  }

  private receive(data: unknown): void {
    const event = typeof data === 'string' ? parseEvent(data) : null;
    const last = this.list().at(-1);
    if (!event || (last && event.seq <= last.seq)) return;
    this.attempts = 0;
    this.list.update((events) => [...events, event]);
    if (event.type === 'incident.closed') this.close();
  }

  private onConnectionError(source: EventSource): void {
    this.state.set('reconnecting');
    this.onDrop();
    if (source.readyState === EventSource.CLOSED) void this.recover(source);
  }

  private async recover(source: EventSource): Promise<void> {
    let problem: ApiProblem | null = null;
    try {
      await this.api.incident(this.incidentId);
    } catch (error) {
      problem = toProblem(error);
    }
    if (source !== this.source) return; // closed meanwhile
    const delay = STREAM_RETRY_MS[this.attempts++];
    if (delay === undefined || (problem && FINAL_CODES.includes(problem.code))) {
      this.drop();
      this.failure.set(problem);
      this.state.set('failed');
      return;
    }
    this.timer = setTimeout(() => {
      this.drop();
      this.connect();
    }, delay);
  }

  private drop(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    this.source?.close();
    this.source = null;
  }
}
