import { ChangeDetectionStrategy, Component, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { installDialog, pressEscape } from '../../testing/dialog';
import { ApiProblem } from '../core/api-problem';
import type { ProposedFix } from '../core/api-types';
import { Banner } from './banner';
import { ConfidenceMeter } from './confidence-meter';
import { ConfirmDialog } from './confirm-dialog';
import { CopyButton } from './copy-button';
import { EmptyState } from './empty-state';
import { ErrorPanel } from './error-panel';
import { EvidenceDialog } from './evidence-dialog';
import { EvidenceList } from './evidence-list';
import {
  type AnyStatus,
  approveLabel,
  categoryLabel,
  describeFix,
  fixDone,
  formatMetric,
  metricLabel,
  tierOf,
} from './labels';
import { Skeleton } from './skeleton';
import { Sparkline, describeTrend } from './sparkline';
import { StatusPill } from './status-pill';

const root = (fixture: ComponentFixture<unknown>): HTMLElement => fixture.nativeElement;
const text = (element: Element | null | undefined): string =>
  (element?.textContent ?? '').replace(/\s+/g, ' ').trim();

describe('StatusPill', () => {
  it.each<[AnyStatus, string, string]>([
    ['healthy', 'Healthy', 'ok'],
    ['degraded', 'Degraded', 'warn'],
    ['down', 'Down', 'bad'],
    ['unknown', 'Unknown', 'unknown'],
    ['investigating', 'Investigating', 'active'],
    ['awaiting_approval', 'Waiting for approval', 'warn'],
    ['fixing', 'Applying fix', 'active'],
    ['verifying', 'Checking recovery', 'active'],
    ['resolved', 'Resolved', 'ok'],
    ['unresolved', 'Not resolved', 'bad'],
    ['rejected', 'Rejected', 'unknown'],
    ['no_incident', 'No incident found', 'unknown'],
    ['invalid', 'Answer failed checks', 'bad'],
    ['error', 'Error', 'bad'],
    ['critical', 'Critical', 'bad'],
    ['warning', 'Warning', 'warn'],
  ])('shows %s as "%s" with an icon', async (status, label, tone) => {
    const fixture = TestBed.createComponent(StatusPill);
    fixture.componentRef.setInput('status', status);
    await fixture.whenStable();
    expect(text(root(fixture))).toBe(label);
    expect(root(fixture).querySelector(`.pill--${tone} svg[aria-hidden="true"]`)).not.toBeNull();
  });
});

describe('Sparkline', () => {
  it('summarises the trend and the current value', () => {
    const rising = [...Array<number>(8).fill(0.004), ...Array<number>(8).fill(0.312)];
    expect(describeTrend('error_rate', rising, 95)).toBe('Error rate 31%, up from 0.4% at 09:20');
    expect(describeTrend('p99_ms', [900, 104], 60)).toBe(
      'p99 latency 104 ms, down from 900 ms at 08:59',
    );
    expect(describeTrend('rps', [13.4, 13.6], 95)).toBe(
      'Requests per second 13.6 req/s, steady since 09:34',
    );
    expect(describeTrend('rps', [13.4, 13.6], null)).toBe(
      'Requests per second 13.6 req/s, steady since the start',
    );
    expect(describeTrend('rps', [], 95)).toBe('Requests per second: no data');
  });

  it('draws the part above the threshold on its own', async () => {
    const fixture = TestBed.createComponent(Sparkline);
    fixture.componentRef.setInput('metric', 'error_rate');
    fixture.componentRef.setInput('values', [0.01, 0.3, 0.3, 0.01, 0.2]);
    fixture.componentRef.setInput('threshold', 0.05);
    fixture.componentRef.setInput('endTick', 95);
    await fixture.whenStable();
    const svg = root(fixture).querySelector('svg');
    expect(svg?.getAttribute('role')).toBe('img');
    expect(svg?.getAttribute('aria-label')).toBe('Error rate 20%, up from 1% at 09:31');
    expect(svg?.querySelectorAll('.sparkline__anomaly')).toHaveLength(2);
    expect(svg?.querySelector('line')).not.toBeNull();
  });

  it('draws steady values through the middle, level with the number beside them', async () => {
    const fixture = TestBed.createComponent(Sparkline);
    fixture.componentRef.setInput('metric', 'rps');
    fixture.componentRef.setInput('values', [50, 50]);
    await fixture.whenStable();
    expect(root(fixture).querySelector('polyline')?.getAttribute('points')).toBe('0,16 120,16');
  });

  it('leaves the threshold out when values are nowhere near it, and copes with little data', async () => {
    const fixture = TestBed.createComponent(Sparkline);
    fixture.componentRef.setInput('metric', 'error_rate');
    fixture.componentRef.setInput('threshold', 0.05);
    for (const values of [[0.001, 0.002], [0.001], [], [0, 0]]) {
      fixture.componentRef.setInput('values', values);
      await fixture.whenStable();
      expect(root(fixture).querySelector('line')).toBeNull();
      expect(root(fixture).querySelector('polyline')?.getAttribute('points')).not.toContain('NaN');
    }
  });
});

describe('labels', () => {
  const fix = (action: ProposedFix['action'], params: ProposedFix['params']): ProposedFix => ({
    action,
    target: 'checkout',
    params,
  });

  it('names a fix the same way all through the flow', () => {
    const rollback = fix('rollback_deploy', { to_version: 'v2.3.0' });
    expect(describeFix(rollback)).toBe('rollback_deploy on checkout to v2.3.0');
    expect(approveLabel(rollback)).toBe('Approve rollback');
    expect(fixDone(rollback, 'approved')).toBe('Rollback approved');
    expect(describeFix(fix('set_flag', { flag: 'x', value: false }))).toBe(
      'set_flag on checkout to turn x off',
    );
    expect(describeFix(fix('scale_service', { replicas: 8 }))).toBe(
      'scale_service on checkout to 8 replicas',
    );
    expect(describeFix(fix('restart_service', {}))).toBe('restart_service on checkout');
  });

  it('formats metrics and names', () => {
    expect(formatMetric('error_rate', 0.0042)).toBe('0.4%');
    expect(formatMetric('pool_util', 0.97)).toBe('97%');
    expect(formatMetric('p99_ms', 3.21)).toBe('3.2 ms');
    expect(formatMetric('rps', 657.2)).toBe('657 req/s');
    expect(formatMetric('queue_depth', 48211)).toBe('48211');
    expect(metricLabel('p99_ms')).toBe('p99 latency');
    expect(metricLabel('toString')).toBe('toString');
    expect(categoryLabel('bad_deploy')).toBe('Bad deploy');
    expect(categoryLabel('something_else')).toBe('something else');
    expect((['gateway', 'service', 'queue', 'cache'] as const).map(tierOf)).toEqual([
      'Edge',
      'Services',
      'Async',
      'Data',
    ]);
  });
});

@Component({
  selector: 'app-host',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Banner, ConfirmDialog, EmptyState, EvidenceDialog, EvidenceList, Skeleton],
  template: `
    <button id="opener" type="button" (click)="confirming.set(true)">Approve rollback</button>
    <app-confirm-dialog
      [open]="confirming()"
      title="Run rollback_deploy on checkout to v2.3.0?"
      confirmLabel="Approve rollback"
      [busy]="busy()"
      [error]="error()"
      (confirmed)="log.push('confirmed')"
      (cancelled)="log.push('cancelled'); confirming.set(false)"
    >
      <p>The shop changes at once.</p>
    </app-confirm-dialog>
    <app-evidence-list [ids]="ids()" [limit]="2" (activated)="shown.set($event)" />
    <app-evidence-dialog [evidenceId]="shown()" [item]="item()" (closed)="shown.set(null)" />
    <app-banner tone="bad" role="alert">
      It broke. <button bannerAction type="button">Fix it</button>
    </app-banner>
    <app-empty-state>No recorded runs yet.</app-empty-state>
    <app-skeleton label="Loading incidents" shape="row" [count]="2" />
  `,
})
class Host {
  readonly confirming = signal(false);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly shown = signal<string | null>(null);
  readonly item = signal<Record<string, unknown> | null>({
    id: 'log:payments:t100:4',
    message: '<img src=x onerror=alert(1)>',
  });
  readonly ids = signal(['log:payments:t100:4', 'trace:t1:1', 'trace:t1:2', 'odd one']);
  readonly log: string[] = [];
}

describe('dialogs, evidence and messages', () => {
  let fixture: ComponentFixture<Host>;
  let host: Host;
  let page: HTMLElement;

  beforeEach(async () => {
    installDialog();
    fixture = TestBed.createComponent(Host);
    host = fixture.componentInstance;
    page = root(fixture);
    document.body.append(page);
    await fixture.whenStable();
  });
  afterEach(() => fixture.destroy());

  const dialog = (selector: string): HTMLDialogElement => {
    const found = page.querySelector<HTMLDialogElement>(`${selector} dialog`);
    if (!found) throw new Error(`no ${selector}`);
    return found;
  };
  const button = (inside: Element, label: string): HTMLButtonElement => {
    const found = [...inside.querySelectorAll('button')].find((b) => text(b).endsWith(label));
    if (!found) throw new Error(`no button "${label}"`);
    return found;
  };
  const openConfirm = async (): Promise<HTMLDialogElement> => {
    const opener = button(page, 'Approve rollback');
    opener.focus();
    opener.click();
    await fixture.whenStable();
    return dialog('app-confirm-dialog');
  };

  it('moves focus to Cancel when it opens and back when Escape closes it', async () => {
    const box = await openConfirm();
    expect(box.open).toBe(true);
    expect(document.activeElement).toBe(button(box, 'Cancel'));
    expect(text(document.getElementById(box.getAttribute('aria-labelledby') ?? ''))).toBe(
      'Run rollback_deploy on checkout to v2.3.0?',
    );
    pressEscape(box);
    await fixture.whenStable();
    expect(box.open).toBe(false);
    expect(host.log).toEqual(['cancelled']);
    expect(document.activeElement?.id).toBe('opener');
  });

  it('confirms only through its button, and closes on a click outside', async () => {
    const box = await openConfirm();
    box.querySelector('h2')?.click();
    expect(host.log).toEqual([]);
    button(box, 'Approve rollback').click();
    expect(host.log).toEqual(['confirmed']);
    box.click();
    await fixture.whenStable();
    expect(host.log).toEqual(['confirmed', 'cancelled']);
    expect(box.open).toBe(false);
  });

  it('stays open while the request runs and shows its error', async () => {
    const box = await openConfirm();
    host.busy.set(true);
    await fixture.whenStable();
    pressEscape(box);
    box.click();
    box.close(); // a browser may close it on a second Escape
    await fixture.whenStable();
    expect(box.open).toBe(true);
    expect(host.log).toEqual([]);
    expect(button(box, 'Cancel').disabled).toBe(true);
    host.busy.set(false);
    host.error.set('The proposed fix changed.');
    await fixture.whenStable();
    expect(text(box.querySelector('[role="alert"]'))).toBe('The proposed fix changed.');
    box.close();
    await fixture.whenStable();
    expect(host.log).toEqual(['cancelled']);
  });

  it('shows the first chips, then all of them, each with its kind', async () => {
    const list = page.querySelector('app-evidence-list')!;
    expect(list.querySelectorAll('li')).toHaveLength(2);
    expect(text(list.querySelector('li'))).toBe('Log line log:payments:t100:4');
    const toggle = button(list, 'Show 2 more');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    toggle.click();
    await fixture.whenStable();
    expect(list.querySelectorAll('li')).toHaveLength(4);
    expect(text(toggle)).toBe('Show fewer');
    expect(text(list.querySelectorAll('li')[3])).toBe('Evidence odd one');
  });

  it('breaks a long evidence ID after its separators, and changes nothing else in it', async () => {
    const id = 'alert:checkout:error_rate_high:t93';
    fixture.componentInstance.ids.set([id, 'runbook:redis-outage#mitigation']);
    await fixture.whenStable();
    const [alert, runbook] = page.querySelectorAll('.chip__id');
    const parts = (chip: Element) => [...chip.querySelectorAll('span')].map((x) => x.textContent);
    expect(alert.textContent).toBe(id);
    expect(parts(alert)).toEqual(['alert:', 'checkout:', 'error_', 'rate_', 'high:', 't93']);
    expect(alert.querySelectorAll('wbr')).toHaveLength(6);
    expect(parts(runbook)).toEqual(['runbook:', 'redis-outage#', 'mitigation']);
  });

  it('shows evidence as text, never as markup', async () => {
    button(page, 'log:payments:t100:4').click();
    await fixture.whenStable();
    const box = dialog('app-evidence-dialog');
    expect(box.open).toBe(true);
    expect(box.querySelector('img')).toBeNull();
    const data = box.querySelector('pre');
    expect(data?.children).toHaveLength(0);
    expect(data?.textContent).toContain('"message": "<img src=x onerror=alert(1)>"');
    expect(text(box)).toContain("Data from the shop's systems. It may be wrong or hostile");
    button(box, 'Close').click();
    await fixture.whenStable();
    expect(box.open).toBe(false);
  });

  it('says so when no tool returned the item', async () => {
    host.item.set(null);
    host.shown.set('trace:t9:9');
    await fixture.whenStable();
    expect(text(dialog('app-evidence-dialog'))).toContain('No tool returned this item');
  });

  it('gives messages, empty lists and loading blocks their roles', () => {
    expect(text(page.querySelector('.banner[role="alert"] .banner__text'))).toBe('It broke.');
    // The element around it must not be a second alert, or screen readers say it twice.
    expect(page.querySelector('app-banner')?.hasAttribute('role')).toBe(false);
    expect(text(page.querySelector('.banner__actions button'))).toBe('Fix it');
    expect(text(page.querySelector('.empty'))).toBe('No recorded runs yet.');
    expect(text(page.querySelector('app-skeleton [role="status"]'))).toBe('Loading incidents');
    expect(page.querySelectorAll('.skeleton[aria-hidden="true"] > *')).toHaveLength(2);
  });
});

describe('ConfidenceMeter', () => {
  it('shows the number as text and in the meter', async () => {
    const fixture = TestBed.createComponent(ConfidenceMeter);
    fixture.componentRef.setInput('value', 0.824);
    await fixture.whenStable();
    expect(text(root(fixture))).toBe('Confidence 82%');
    expect(root(fixture).querySelector('meter')?.value).toBe(82);
    fixture.componentRef.setInput('value', 7);
    await fixture.whenStable();
    expect(text(root(fixture))).toBe('Confidence 100%');
  });
});

describe('ErrorPanel and CopyButton', () => {
  const writeText = vi.fn<(value: string) => Promise<void>>();
  beforeEach(() => {
    writeText.mockReset().mockResolvedValue();
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  });

  it('says what happened, what to do, and copies the request ID', async () => {
    const fixture = TestBed.createComponent(ErrorPanel);
    const retried = vi.fn();
    fixture.componentInstance.retry.subscribe(retried);
    fixture.componentRef.setInput(
      'problem',
      new ApiProblem({ status: 500, code: 'internal', message: 'x', requestId: 'req-1' }),
    );
    await fixture.whenStable();
    const panel = root(fixture).querySelector('[role="alert"]');
    expect(text(panel)).toContain('Something went wrong on the server.');
    expect(text(panel)).toContain('Request ID req-1');
    const [copy, retry] = panel?.querySelectorAll('button') ?? [];
    copy?.click();
    await vi.waitFor(() => expect(text(copy)).toBe('Copied'));
    expect(writeText).toHaveBeenCalledWith('req-1');
    retry?.click();
    expect(retried).toHaveBeenCalledOnce();
  });

  it('says so when copying is not possible', async () => {
    writeText.mockRejectedValue(new Error('denied'));
    const fixture = TestBed.createComponent(CopyButton);
    fixture.componentRef.setInput('text', 'abc');
    await fixture.whenStable();
    root(fixture).querySelector('button')?.click();
    await vi.waitFor(() => expect(text(root(fixture))).toContain("Couldn't copy."));
  });
});
