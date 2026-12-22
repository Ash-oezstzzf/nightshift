import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { NO_INCIDENT, RESOLVED, SAMPLE_INDEX, SAMPLE_REPLAYS } from '../../testing/fixtures';
import { ReplayPlayer } from './replay-player';
import { ReplayService } from './replay.service';

const { events } = RESOLVED;
const at = (type: string): number => events.find((e) => e.type === type)?.at_ms ?? -1;

describe('ReplayPlayer', () => {
  let player: ReplayPlayer;
  beforeEach(() => {
    vi.useFakeTimers();
    player = new ReplayPlayer(events);
  });
  afterEach(() => {
    player.dispose();
    vi.useRealTimers();
  });
  const types = () => player.events().map((event) => event.type);

  it('waits for play() and then follows the recorded times', () => {
    vi.advanceTimersByTime(60_000);
    expect(player.events()).toEqual([]);
    player.play();
    expect(types()).toEqual(['incident.opened']);
    const second = events[1]?.at_ms ?? 0;
    vi.advanceTimersByTime(second - 1);
    expect(types()).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(types()).toEqual(['incident.opened', 'step.started']);
  });

  it.each([2, 4] as const)('plays %ix as fast', (speed) => {
    player.setSpeed(speed);
    player.play();
    const second = events[1]?.at_ms ?? 0;
    vi.advanceTimersByTime(second / speed - 2);
    expect(types()).toHaveLength(1);
    vi.advanceTimersByTime(3);
    expect(types()).toHaveLength(2);
  });

  it('keeps its place when paused and when the speed changes', () => {
    player.play();
    vi.advanceTimersByTime(3_000);
    player.pause();
    expect(player.state()).toBe('paused');
    expect(player.positionMs()).toBe(3_000);
    vi.advanceTimersByTime(60_000);
    expect(types()).toHaveLength(1);
    player.play();
    vi.advanceTimersByTime(1_000);
    expect(player.positionMs()).toBe(4_000);
    player.setSpeed(4);
    vi.advanceTimersByTime(250);
    expect(player.positionMs()).toBe(5_000);
    expect(types()).toContain('step.finished');
  });

  it('stops at the approval until a person approves, then plays to the end', () => {
    player.play();
    vi.advanceTimersByTime(10 * 60_000);
    expect(player.state()).toBe('awaiting_decision');
    expect(types().at(-1)).toBe('approval.requested');
    expect(player.positionMs()).toBe(at('approval.requested'));

    expect(player.approve()).toBe(true);
    expect(player.approve()).toBe(false);
    vi.advanceTimersByTime(at('approval.decided') - at('approval.requested') + 1);
    expect(types().at(-1)).toBe('approval.decided');
    vi.advanceTimersByTime(10 * 60_000);
    expect(player.state()).toBe('ended');
    expect(player.events()).toEqual(events);
    expect(player.positionMs()).toBe(events.at(-1)?.at_ms);
  });

  it('ends after a rejection and can start again', () => {
    player.setSpeed('instant');
    player.play();
    expect(player.state()).toBe('awaiting_decision');
    expect(player.reject()).toBe(true);
    expect([player.state(), player.rejected()]).toEqual(['ended', true]);
    vi.advanceTimersByTime(60_000);
    expect(types().at(-1)).toBe('approval.requested');
    player.setSpeed(1);
    player.restart();
    expect([player.state(), player.rejected()]).toEqual(['playing', false]);
    expect(types()).toEqual(['incident.opened']);
  });

  it('plays a whole run at once when nothing needs approval', () => {
    const quiet = new ReplayPlayer(NO_INCIDENT.events);
    quiet.setSpeed('instant');
    quiet.play();
    expect(quiet.state()).toBe('ended');
    expect(quiet.events()).toEqual(NO_INCIDENT.events);
    expect([quiet.approve(), quiet.reject()]).toEqual([false, false]);
  });
});

describe('ReplayService', () => {
  let service: ReplayService;
  let http: HttpTestingController;
  const base = new URL('replays/', document.baseURI).href;
  const [sample] = SAMPLE_REPLAYS;
  if (!sample) throw new Error('fixture');

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(ReplayService);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  it('lists the recordings and drops entries it cannot use', async () => {
    const answer = service.index();
    http.expectOne(`${base}index.json`).flush([...SAMPLE_INDEX, { id: '../x', title: 'x' }, null]);
    expect(await answer).toEqual(SAMPLE_INDEX);
    const bad = service.index();
    http.expectOne(`${base}index.json`).flush({});
    await expect(bad).rejects.toMatchObject({ code: 'bad_recording' });
  });

  it('loads a recording', async () => {
    const answer = service.load(sample.id);
    http.expectOne(`${base}${sample.id}.json`).flush(sample);
    expect((await answer).events).toHaveLength(sample.events.length);
  });

  it.each([
    ['another format', { ...sample, format: 'nightshift-replay/2' }],
    ['another ID', { ...sample, id: 'other' }],
    ['no events', { ...sample, events: [] }],
    ['a broken event', { ...sample, events: [{ type: 'nope', seq: 0, at_ms: 0, data: {} }] }],
    ['no object', []],
  ])('refuses %s', async (_name, body) => {
    const answer = service.load(sample.id);
    http.expectOne(`${base}${sample.id}.json`).flush(body);
    await expect(answer).rejects.toMatchObject({ code: 'bad_recording' });
  });

  it('never builds an address from a strange ID', async () => {
    await expect(service.load('../secrets')).rejects.toMatchObject({ code: 'not_found' });
  });

  it('tells missing from unreachable', async () => {
    const missing = service.load('abc');
    http.expectOne(`${base}abc.json`).flush('', { status: 404, statusText: 'x' });
    await expect(missing).rejects.toMatchObject({ code: 'not_found' });
    const away = service.load('abc');
    http.expectOne(`${base}abc.json`).error(new ProgressEvent('error'));
    await expect(away).rejects.toMatchObject({ code: 'offline' });
  });
});
