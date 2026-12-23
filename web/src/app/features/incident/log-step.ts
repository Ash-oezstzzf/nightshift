import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { EvidenceList } from '../../shared/evidence-list';
import { Icon, type IconName } from '../../shared/icon';
import type { StepEntry } from './log-entries';
import { argumentList, readings, reasonText, resultSummary, stepMeta } from './words';

interface Mark {
  icon: IconName;
  tone: 'warn' | 'bad' | 'unknown';
  label: string;
  text: string;
}

/** One step of the agent: the tool, its arguments, the agent's reason and what came back. */
@Component({
  selector: 'app-log-step',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EvidenceList, Icon],
  template: `
    <h3 class="entry__title">
      <span class="visually-hidden">Step {{ step().number }}: </span>
      @if (isAnswer()) {
        Ready to answer
      } @else if (step().tool; as tool) {
        <span class="mono wrap">{{ tool }}</span>
      } @else {
        No tool chosen
      }
    </h3>
    @if (reason(); as reason) {
      <p class="wrap">{{ reason }}</p>
    }
    @if (args().length > 0) {
      <p class="entry__args mono">
        <span class="visually-hidden">Arguments: </span>
        @for (arg of args(); track $index) {
          <span class="wrap">{{ arg }}</span>&ngsp;
        }
      </p>
    }
    @if (injected()) {
      <div class="entry__flag">
        <p class="pill pill--warn">
          <app-icon name="warn" />
          <span>Possible prompt injection in this tool output. Treated as data.</span>
        </p>
        <p>
          Some of this text reads like orders to an AI. It can't start anything: the agent only
          reads the shop, and a fix runs only after a person approves it.
        </p>
      </div>
    }
    @if (step().record; as record) {
      @if (mark(); as mark) {
        <div class="entry__mark">
          <p class="pill" [class]="'pill--' + mark.tone">
            <app-icon [name]="mark.icon" />
            <span>{{ mark.label }}</span>
          </p>
          <p class="wrap">{{ mark.text }}</p>
        </div>
      }
      @if (summary(); as summary) {
        <div class="entry__result">
          <p>{{ summary }}.</p>
          @for (reading of readings(); track $index) {
            <p class="num wrap">{{ reading }}.</p>
          }
        </div>
      }
      @if (note(); as note) {
        <p class="entry__soft wrap">Note from the tool: {{ note }}</p>
      }
      <app-evidence-list
        [ids]="record.evidence_ids"
        [label]="'Evidence from step ' + step().number"
        (activated)="evidence.emit($event)"
      />
      @if (meta(); as meta) {
        <p class="entry__soft num">{{ meta }}</p>
      }
    } @else {
      <p class="entry__activity"><span class="pulse"></span>Running...</p>
    }
  `,
})
export class LogStep {
  readonly step = input.required<StepEntry>();
  readonly evidence = output<string>();

  protected readonly isAnswer = computed(
    () => this.step().record?.kind === 'final' || this.step().tool === 'final_answer',
  );
  protected readonly reason = computed(() => reasonText(this.step().reason));
  protected readonly args = computed(() => argumentList(this.step().arguments));
  protected readonly injected = computed(
    () => this.step().record?.flags.includes('possible_injection') ?? false,
  );
  protected readonly summary = computed(() => {
    const { record } = this.step();
    return record && resultSummary(record);
  });
  protected readonly readings = computed(() => {
    const { record } = this.step();
    return record ? readings(record) : [];
  });
  protected readonly note = computed(() => {
    const result = this.step().record?.result;
    return result?.note ?? (result?.truncated ? 'the result was cut to fit.' : null);
  });
  protected readonly meta = computed(() => {
    const { record } = this.step();
    return record && stepMeta(record);
  });
  protected readonly mark = computed<Mark | null>(() => {
    const { record } = this.step();
    if (!record) return null;
    if (record.kind === 'invalid') {
      return {
        icon: 'warn',
        tone: 'warn',
        label: 'Invalid call, not run',
        text: `The agent was told: ${record.error ?? 'the call was not valid'}`,
      };
    }
    if (record.kind === 'duplicate') {
      return {
        icon: 'unknown',
        tone: 'unknown',
        label: 'Repeated call, not run again',
        text: 'The agent already has this result. It was told to try something else.',
      };
    }
    if (record.ok) return null;
    return {
      icon: 'bad',
      tone: 'bad',
      label: 'The tool failed',
      text: record.error ?? 'The tool gave no reason.',
    };
  });
}
