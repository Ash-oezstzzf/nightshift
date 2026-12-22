import type { IncidentEvent } from '../app/core/api-types';

/** An EventSource the test drives. */
export class FakeEventSource extends EventTarget {
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];

  readyState = 0;
  readonly url: string;

  constructor(url: string) {
    super();
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  static get last(): FakeEventSource {
    const source = FakeEventSource.instances.at(-1);
    if (!source) throw new Error('no EventSource was opened');
    return source;
  }

  close(): void {
    this.readyState = 2;
  }

  connected(): void {
    this.readyState = 1;
    this.dispatchEvent(new Event('open'));
  }

  send(event: IncidentEvent): void {
    this.dispatchEvent(
      new MessageEvent(event.type, { data: JSON.stringify(event), lastEventId: String(event.seq) }),
    );
  }

  sendRaw(type: string, data: string): void {
    this.dispatchEvent(new MessageEvent(type, { data }));
  }

  /** `gaveUp`: an HTTP error, after which the browser does not try again. */
  fail(gaveUp: boolean): void {
    this.readyState = gaveUp ? 2 : 0;
    this.dispatchEvent(new Event('error'));
  }
}
