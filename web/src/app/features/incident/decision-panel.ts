import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DOCUMENT,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  signal,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { type ApiProblem, forbiddenText } from '../../core/api-problem';
import { AuthService } from '../../core/auth.service';
import type { Decision, IncidentSource } from '../../core/incident-source';
import { tickToClock } from '../../core/time';
import { ConfirmDialog } from '../../shared/confirm-dialog';
import { ErrorPanel } from '../../shared/error-panel';
import { Icon } from '../../shared/icon';
import { approveLabel, describeFix, fixDone } from '../../shared/labels';
import {
  type ErrorTexts,
  applyServerErrors,
  errorText,
  focusFirstInvalid,
  printable,
} from '../forms/form-errors';
import { asSentence, fixFacts, fixSentence, refusalText, stepNames } from './words';

const MAX_NOTE = 500;
const NOTE_ERRORS: ErrorTexts = {
  maxlength: `Keep it to ${MAX_NOTE} characters.`,
  printable: 'Remove the control characters. Letters, digits, signs and new lines are fine.',
};

/** Refusals that make the open question pointless: the page has to catch up first. */
const OUT_OF_DATE: readonly ApiProblem['code'][] = ['stale_proposal', 'wrong_state'];

/** The proposed fix, who may decide, the decision itself, and what became of it. */
@Component({
  selector: 'app-decision-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ConfirmDialog, ErrorPanel, Icon, NgTemplateOutlet, ReactiveFormsModule],
  template: `
    @if (fix(); as fix) {
      <section class="panel" aria-labelledby="fix-title">
        <h2 class="panel__title decision__title" id="fix-title" tabindex="-1" #title>
          Proposed fix
        </h2>
        <div class="stack">
          <p class="facts__main wrap">{{ sentence() }}</p>
          <dl class="facts facts--exact">
            @for (fact of facts(); track fact.name) {
              <div class="facts__row">
                <dt class="mono">{{ fact.name }}</dt>
                <dd class="mono wrap">{{ fact.value }}</dd>
              </div>
            }
          </dl>
          <div class="stack decision__state" [class.decision__state--held]="wasOpen()">
            @if (waiting()) {
              @if (injected(); as steps) {
                <p class="caution">
                  <app-icon name="warn" />
                  <span>
                    Possible prompt injection in {{ steps }}: a tool result reads like orders to an
                    AI. Check that the evidence supports this fix.
                  </span>
                </p>
              }
              @if (problem(); as problem) {
                <app-error-panel
                  [problem]="problem"
                  [what]="refusal()"
                  action="Your decision was not recorded."
                  retryLabel="Reload the incident"
                  (retry)="reload()"
                />
              }
              <p class="soft" id="decision-hint">{{ hint() }}</p>
              <div class="decision__actions">
                <button
                  type="button"
                  class="button button--primary"
                  aria-describedby="decision-hint"
                  [disabled]="locked()"
                  (click)="ask('approved')"
                >
                  {{ approve() }}
                </button>
                <button
                  type="button"
                  class="button button--danger"
                  aria-describedby="decision-hint"
                  [disabled]="locked()"
                  (click)="ask('rejected')"
                >
                  Reject fix
                </button>
              </div>
            } @else {
              @if (outcome(); as outcome) {
                <p class="verdict" [class]="'verdict--' + outcome.tone">
                  <app-icon [name]="outcome.icon" />
                  <span class="wrap">{{ outcome.text }}</span>
                </p>
              }
              @if (progress().approval?.note; as note) {
                <blockquote class="quote wrap">{{ note }}</blockquote>
              }
              @if (applied(); as applied) {
                <p class="verdict" [class]="'verdict--' + applied.tone">
                  <app-icon [name]="applied.icon" />
                  <span class="wrap">{{ applied.text }}</span>
                </p>
              }
            }
          </div>
        </div>
      </section>
      <app-confirm-dialog
        [open]="asking() === 'approved'"
        [title]="'Run ' + described() + '?'"
        [confirmLabel]="approve()"
        [busy]="busy()"
        [error]="error()"
        (confirmed)="decide()"
        (cancelled)="cancel()"
      >
        <dl class="facts facts--exact">
          @for (fact of facts(); track fact.name) {
            <div class="facts__row">
              <dt class="mono">{{ fact.name }}</dt>
              <dd class="mono wrap">{{ fact.value }}</dd>
            </div>
          }
        </dl>
        @if (injected(); as steps) {
          <p class="caution">
            <app-icon name="warn" />
            <span>Possible prompt injection in {{ steps }}. Check the evidence first.</span>
          </p>
        }
        @if (recorded()) {
          <p>This is a recorded run: nothing real changes, and the replay goes on.</p>
        } @else {
          <p>This changes the shop. Nightshift then checks whether it recovered.</p>
          @if (asking() === 'approved') {
            <ng-container [ngTemplateOutlet]="noteField" />
          }
        }
      </app-confirm-dialog>
      <app-confirm-dialog
        [open]="asking() === 'rejected'"
        title="Reject this fix?"
        confirmLabel="Reject fix"
        tone="danger"
        [busy]="busy()"
        [error]="error()"
        (confirmed)="decide()"
        (cancelled)="cancel()"
      >
        <p>
          {{ sentence() }}
          {{
            recorded()
              ? 'The recorded run went on with an approval, so the replay ends if you reject.'
              : 'If you reject it, the shop stays as it is and the incident closes.'
          }}
        </p>
        @if (!recorded() && asking() === 'rejected') {
          <ng-container [ngTemplateOutlet]="noteField" />
        }
      </app-confirm-dialog>
      <ng-template #noteField>
        <form class="field" novalidate [formGroup]="form" (ngSubmit)="decide()">
          <label class="field__label" for="decision-note">Note (optional)</label>
          <textarea
            id="decision-note"
            class="input"
            rows="3"
            formControlName="note"
            [readonly]="busy()"
            [attr.aria-invalid]="noteError() ? true : null"
            [attr.aria-describedby]="noteError() ? 'note-error note-hint' : 'note-hint'"
          ></textarea>
          @if (noteError(); as text) {
            <p id="note-error" class="field__error">{{ text }}</p>
          }
          <p id="note-hint" class="field__hint decision__hint">
            <span>Kept in the log and the audit trail.</span>
            <span class="num">{{ length() }} of {{ maxNote }}</span>
          </p>
        </form>
      </ng-template>
    }
  `,
})
export class DecisionPanel {
  readonly source = input.required<IncidentSource>();

  private readonly auth = inject(AuthService);
  private readonly document = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly title = viewChild<ElementRef<HTMLElement>>('title');

  protected readonly maxNote = MAX_NOTE;
  protected readonly form = new FormGroup({
    note: new FormControl('', {
      nonNullable: true,
      validators: [Validators.maxLength(MAX_NOTE), printable],
    }),
  });
  private readonly note = toSignal(this.form.controls.note.valueChanges, { initialValue: '' });
  protected readonly length = computed(() => this.note().length);
  private readonly submitted = signal(false);

  protected readonly progress = computed(() => this.source().progress());
  protected readonly recorded = computed(() => this.source().mode === 'replay');
  protected readonly fix = computed(() => this.progress().proposal?.fix ?? null);
  protected readonly facts = computed(() => fixFacts(this.fix() ?? NO_FIX));
  protected readonly sentence = computed(() => fixSentence(this.fix() ?? NO_FIX));
  protected readonly described = computed(() => describeFix(this.fix() ?? NO_FIX));
  protected readonly approve = computed(() => approveLabel(this.fix() ?? NO_FIX));

  /** Which question is open. */
  protected readonly asking = signal<Decision | null>(null);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  /** A refusal that needs the page to be loaded again. */
  protected readonly problem = signal<ApiProblem | null>(null);
  protected readonly refusal = computed(() => {
    const problem = this.problem();
    return problem && refusalText(problem, this.auth.role());
  });
  /** What the server accepted, until its event arrives. A replay that starts over forgets it. */
  private readonly sent = linkedSignal<boolean, Decision | null>({
    source: computed(() => this.source().status() === 'awaiting_approval'),
    computation: () => null,
  });

  protected readonly waiting = computed(() => {
    // Read every time: a linked signal nobody reads misses that the wait ended and began again.
    const sent = this.sent();
    return this.source().status() === 'awaiting_approval' && sent === null;
  });
  /** The person saw the open question, so its answer keeps the room the buttons had. */
  protected readonly wasOpen = signal(false);
  protected readonly mayDecide = computed(() => this.recorded() || this.auth.can('approver'));
  /** After a refusal that the proposal is out of date, only a reload leads on. */
  protected readonly locked = computed(() => !this.mayDecide() || this.problem() !== null);
  protected readonly hint = computed(() => {
    if (this.recorded()) {
      return 'This is a recorded run. Your decision only steers the replay.';
    }
    const role = this.auth.role();
    return role && !this.mayDecide()
      ? forbiddenText(role, 'approve fixes', 'approver')
      : 'Nothing runs until you decide. Your name goes into the audit log.';
  });
  /** "step 2", when a tool result was flagged. */
  protected readonly injected = computed(() => {
    const flagged = this.progress().steps.filter((step) =>
      step.record.flags.includes('possible_injection'),
    );
    return flagged.length > 0 ? stepNames(flagged.map((step) => step.record.index)) : null;
  });

  protected readonly outcome = computed(() => {
    const fix = this.fix();
    const { approval } = this.progress();
    const rejectedHere = this.source().status() === 'rejected' ? 'rejected' : null;
    const decision = approval?.decision ?? this.sent() ?? rejectedHere;
    if (!fix || !decision) return null;
    const who = approval ? ` by ${approval.by} at ${tickToClock(approval.tick)}` : '';
    const after = decision === 'rejected' ? ' The shop was not changed.' : '';
    const approved = decision === 'approved';
    return {
      icon: approved ? ('ok' as const) : ('unknown' as const),
      tone: approved ? 'ok' : 'unknown',
      text: `${fixDone(fix, decision)}${who}.${after}`,
    };
  });
  protected readonly applied = computed(() => {
    const { action, error } = this.progress();
    if (action?.ok) return { icon: 'ok' as const, tone: 'ok', text: asSentence(action.message) };
    if (action) {
      return {
        icon: 'bad' as const,
        tone: 'bad',
        text: `The fix didn't run: ${asSentence(action.message)}`,
      };
    }
    // Only a run that failed after the approval gets here; look before acting again.
    return error === null
      ? null
      : {
          icon: 'bad' as const,
          tone: 'bad',
          text: `${error} Check the shop before you start again.`,
        };
  });

  constructor() {
    effect(() => {
      if (this.waiting()) this.wasOpen.set(true);
    });
    // Someone else decided, or the replay moved on, while the question was open.
    effect(() => {
      if (this.waiting() || this.busy() || this.asking() === null) return;
      this.asking.set(null);
      this.focusTitle();
    });
  }

  /** Called by the page's "Go to the decision". */
  focusTitle(): void {
    afterNextRender(
      () => {
        const title = this.title()?.nativeElement;
        title?.focus({ preventScroll: true });
        title?.scrollIntoView({ block: 'nearest' });
      },
      { injector: this.injector },
    );
  }

  protected ask(decision: Decision): void {
    this.error.set(null);
    this.problem.set(null);
    this.submitted.set(false);
    this.asking.set(decision);
  }

  protected cancel(): void {
    this.asking.set(null);
  }

  protected noteError(): string | null {
    return errorText(this.form.controls.note, NOTE_ERRORS, this.submitted());
  }

  protected async decide(): Promise<void> {
    const decision = this.asking();
    if (!decision || this.busy()) return;
    this.submitted.set(true);
    this.error.set(null);
    if (this.form.invalid) {
      focusFirstInvalid(this.host, this.injector);
      return;
    }
    this.busy.set(true);
    const source = this.source();
    const note = this.form.controls.note.value;
    const result = await (decision === 'approved' ? source.approve(note) : source.reject(note));
    this.busy.set(false);
    if (result.ok) {
      this.form.reset();
      this.asking.set(null);
      if (this.source().status() === 'awaiting_approval') this.sent.set(decision);
      this.focusTitle();
      return;
    }
    const { problem } = result;
    if (OUT_OF_DATE.includes(problem.code)) {
      this.asking.set(null);
      this.problem.set(problem);
      this.focusTitle();
      return;
    }
    const rest = applyServerErrors(problem, this.form.controls);
    if (this.form.invalid) focusFirstInvalid(this.host, this.injector);
    else this.error.set([refusalText(problem, this.auth.role()), ...rest].join(' '));
  }

  protected reload(): void {
    this.document.location.reload();
  }
}

const NO_FIX = { action: 'none', target: 'none', params: {} } as const;
