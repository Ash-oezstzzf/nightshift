let next = 0;

/** A document-unique ID, to tie labels and descriptions to their elements. */
export function uniqueId(prefix: string): string {
  return `${prefix}-${++next}`;
}
