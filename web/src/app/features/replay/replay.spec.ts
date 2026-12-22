import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { installDialog } from '../../../testing/dialog';
import { SAMPLE_INDEX, SAMPLE_REPLAYS } from '../../../testing/fixtures';
import { installScrolling } from '../../../testing/intersection';
import { clean } from '../../../testing/text';
import { ApiClient } from '../../core/api-client';
import { ApiProblem } from '../../core/api-problem';
import type { ReplayFile } from '../../core/api-types';
import { ReplayService } from '../../core/replay.service';
import { SETTLE_MS } from '../incident/incident-view';
import { ReplayListPage } from './replay-list.page';
import { ReplayPage } from './replay.page';

const failure = (code: 'offline' | 'bad_recording' | 'not_found', message = ''): ApiProblem =>
  new ApiProblem({ status: 0, code, message });

describe('Replay', () => {
  const replays = { index: vi.fn(), load: vi.fn() };
  let fixture: ComponentFixture<unknown>;
  let page: HTMLElement;

  beforeEach(() => {
    vi.useFakeTimers();
    installDialog();
    installScrolling();
    replays.index.mockReset().mockResolvedValue(SAMPLE_INDEX);
    replays.load.mockReset().mockResolvedValue(SAMPLE_REPLAYS[0]!);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiClient, useValue: {} },
        { provide: ReplayService, useValue: replays },
      ],
    });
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
  async function show(next: ComponentFixture<unknown>): Promise<void> {
    fixture = next;
    page = fixture.nativeElement as HTMLElement;
    document.body.append(page);
    await pass(0);
  }
  const text = (selector: string): string => clean(page.querySelector(selector));
  const button = (label: string, scope: ParentNode = page): HTMLButtonElement => {
    const found = [...scope.querySelectorAll('button')].find((b) => clean(b).startsWith(label));
    if (!found) throw new Error(`no button ${label}`);
    return found;
  };
  async function press(label: string, scope?: ParentNode): Promise<void> {
    button(label, scope).click();
    await pass(0);
  }

  describe('list', () => {
    const list = () => show(TestBed.createComponent(ReplayListPage));

    it('shows how each run ended and that samples are not recordings', async () => {
      await list();
      expect(page.querySelectorAll('.run')).toHaveLength(4);
      expect(text('.replay-note')).toContain('They are not recorded model runs.');
      expect(text('.run')).toContain('Resolved Sample, not a recorded model run');
      expect(page.querySelector('.run a')?.getAttribute('href')).toBe(
        '/replays/sample-checkout-deploy',
      );
    });

    it('names the model and the date of a real recording', async () => {
      const real = { ...SAMPLE_INDEX[0]!, sample: false };
      replays.index.mockResolvedValue([real, SAMPLE_INDEX[1]]);
      await list();
      expect(text('.run')).toContain('Resolved qwen3:4b, 17 Dec 2026');
      expect(text('.replay-note')).toContain('Runs marked "Sample"');
      fixture.destroy();
      replays.index.mockResolvedValue([real]);
      await list();
      expect(page.querySelector('.replay-note')).toBeNull();
    });

    it('is loading, then empty', async () => {
      let answer: (runs: []) => void = () => undefined;
      replays.index.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      await list();
      expect(text('[role="status"]')).toBe('Loading the recorded runs');
      answer([]);
      await pass(0);
      expect(text('.empty')).toBe('No recorded runs yet.');
    });

    it('tries again after a failure', async () => {
      replays.index.mockRejectedValueOnce(failure('offline', "The runs can't be loaded."));
      await list();
      expect(text('[role="alert"]')).toContain("The runs can't be loaded.");
      await press('Try again');
      expect(page.querySelectorAll('.run')).toHaveLength(4);
    });

    it('says when the list is broken', async () => {
      replays.index.mockRejectedValueOnce(failure('bad_recording'));
      await list();
      expect(text('[role="alert"]')).toContain("The list of runs can't be read.");
    });
  });

  describe('one run', () => {
    async function open(id = 'sample-checkout-deploy'): Promise<void> {
      const next = TestBed.createComponent(ReplayPage);
      next.componentRef.setInput('id', id);
      await show(next);
      await pass(SETTLE_MS);
    }
    const steps = (): number => page.querySelectorAll('app-log-step').length;
    const speed = async (label: string): Promise<void> => {
      const option = [...page.querySelectorAll('label')].find((l) => clean(l) === label);
      option?.querySelector('input')?.click();
      await pass(0);
    };

    it('plays, pauses, goes faster and starts again', async () => {
      await open();
      expect(text('.replay-bar__title')).toContain('It is not a recorded model run.');
      expect(text('.replay-bar__time')).toBe('0:00 of 1:03');
      expect(button('Pause')).toBeTruthy();
      await pass(4_300);
      expect(steps()).toBe(1);
      await press('Pause');
      expect(text('.replay-bar')).toContain('Paused.');
      expect(page.querySelector('.log--still')).not.toBeNull();
      await pass(60_000);
      expect(steps()).toBe(1);
      await speed('4x');
      await press('Play');
      await pass(5_000);
      expect(steps()).toBeGreaterThan(3);
      await press('Restart');
      expect(steps()).toBe(0);
      expect(button('Pause')).toBeTruthy();
    });

    it('waits for the decision, then goes on after an approval', async () => {
      await open();
      await speed('4x');
      await pass(20_000);
      expect(text('.replay-bar')).toContain('Waiting for you: approve or reject the fix.');
      expect(button('Play').getAttribute('aria-disabled')).toBe('true');
      await press('Play'); // does nothing
      expect(text('#decision-hint')).toContain('This is a recorded run.');
      await press('Approve rollback');
      const dialog = page.querySelector('dialog[open]')!;
      expect(clean(dialog)).toContain('nothing real changes');
      expect(dialog.querySelector('textarea')).toBeNull();
      await press('Approve rollback', dialog);
      await pass(20_000);
      expect(text('.replay-bar')).toContain('The run ended.');
      expect(text('.incident-head app-status-pill')).toBe('Resolved');
      expect(page.querySelector<HTMLProgressElement>('progress')?.value).toBe(100);
      // Watching it again asks again.
      await press('Restart');
      await pass(20_000);
      expect(button('Approve rollback').disabled).toBe(false);
    });

    it('ends with a note after a rejection, and can start again', async () => {
      await open();
      await speed('4x');
      await pass(20_000);
      await press('Reject fix');
      await press('Reject fix', page.querySelector('dialog[open]')!);
      expect(text('.replay-bar')).toContain('Ended with your rejection.');
      expect(text('.log')).toContain('The recorded run continued with an approval');
      expect(text('.incident-head app-status-pill')).toBe('Rejected');
      await press('Restart');
      await pass(20_000);
      expect(button('Approve rollback').disabled).toBe(false);
    });

    it('names the model and date of a real recording', async () => {
      const file: ReplayFile = { ...SAMPLE_REPLAYS[0]!, sample: false };
      replays.load.mockResolvedValue(file);
      await open();
      expect(text('.replay-bar__title')).toBe('Recorded run: qwen3:4b, 17 Dec 2026');
    });

    it('loads before anything shows', async () => {
      replays.load.mockReturnValue(new Promise(() => undefined));
      await open();
      expect(text('h1')).toBe('Loading the recorded run');
      expect(page.querySelector('.replay-bar')).toBeNull();
    });

    it.each([
      ['not_found', 'Recorded run not found', "There's no recorded run at this address."],
      ['bad_recording', 'Recorded run not available', "This recorded run can't be read."],
    ] as const)('%s: says so and leads back to the list', async (code, title, words) => {
      replays.load.mockRejectedValue(failure(code));
      await open();
      expect(text('h1')).toBe(title);
      expect(text('[role="alert"]')).toContain(words);
      expect(page.querySelector('.incident-head a')?.getAttribute('href')).toBe('/replays');
      expect(page.querySelector('.replay-bar')).toBeNull();
      expect(clean(page)).not.toContain('Try again');
    });
  });
});
