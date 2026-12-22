import { Injector, afterNextRender } from '@angular/core';
import type { AbstractControl, ValidationErrors, ValidatorFn } from '@angular/forms';
import type { ApiProblem } from '../../core/api-problem';

/** The words for each way a field can be wrong, by validator name. */
export type ErrorTexts = Readonly<Record<string, string>>;

/** The server's own words for a field, kept as one more validation error until the field changes. */
const SERVER = 'server';

/**
 * What to say under a field, or null. A field is only corrected after the person tried to send the form
 * or left the field with something in it.
 */
export function errorText(
  control: AbstractControl,
  texts: ErrorTexts,
  submitted: boolean,
): string | null {
  if (!control.errors || !(submitted || (control.touched && control.dirty))) return null;
  const server: unknown = control.errors[SERVER];
  if (typeof server === 'string') return server;
  const key = Object.keys(control.errors)[0] ?? '';
  return texts[key] ?? 'Check this value.';
}

/**
 * Puts the server's field errors on their controls. Returns the messages that belong to no control here,
 * so that nothing the server said gets lost.
 */
export function applyServerErrors(
  problem: ApiProblem,
  controls: Readonly<Record<string, AbstractControl>>,
): string[] {
  const rest: string[] = [];
  for (const [field, message] of Object.entries(problem.fields)) {
    const control = Object.hasOwn(controls, field) ? controls[field] : undefined;
    if (control) control.setErrors({ [SERVER]: message });
    else rest.push(`${field}: ${message}`);
  }
  return rest;
}

/** Moves focus to the first field marked invalid, once the page shows the marks. */
export function focusFirstInvalid(host: HTMLElement, injector: Injector): void {
  afterNextRender(() => host.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(), {
    injector,
  });
}

/** Text without control characters (tab and new lines are fine), like the server's rule for notes. */
export const printable: ValidatorFn = (control): ValidationErrors | null =>
  // eslint-disable-next-line no-control-regex -- control characters are what it looks for
  /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(String(control.value ?? '')) ? { printable: true } : null;

/** Something other than spaces. */
export const notBlank: ValidatorFn = (control): ValidationErrors | null =>
  String(control.value ?? '').trim() === '' ? { required: true } : null;

export const wholeNumber: ValidatorFn = (control): ValidationErrors | null =>
  control.value === null || Number.isInteger(control.value) ? null : { whole: true };
