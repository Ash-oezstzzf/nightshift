import { DestroyRef, type Signal, computed, effect, inject, untracked } from '@angular/core';
import type { IncidentSource } from './incident-source';
import { ShiftClockService } from './shift-clock.service';

/**
 * The source for the ID in the address, owned by the calling component: opened when first read, swapped
 * (closing the old one) when the ID changes, and closed with the component. It also keeps the shift clock
 * in the header on the incident's time.
 */
export function ownedSource(
  id: Signal<string>,
  open: (id: string) => IncidentSource,
): Signal<IncidentSource> {
  let current: IncidentSource | null = null;
  inject(DestroyRef).onDestroy(() => current?.close());
  const source = computed(() => {
    const key = id();
    // Opening and closing touch other signals; none of them may count as a dependency.
    return untracked(() => {
      current?.close();
      current = open(key);
      return current;
    });
  });
  const clock = inject(ShiftClockService);
  effect(() => {
    const tick = source().tick();
    if (tick !== null) clock.set(tick);
  });
  return source;
}
