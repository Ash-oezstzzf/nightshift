import type { ReplayFile, ReplayIndexEntry } from '../../app/core/api-types';
import { INJECTION, MANY_STEPS, NO_INCIDENT, RESOLVED } from './incidents';
import { replayOf } from './script';

/** Sample runs made by hand, for tests only. public/replays holds recordings of the real model. */
export const SAMPLE_REPLAYS: readonly ReplayFile[] = [
  replayOf(RESOLVED, 'sample-checkout-deploy'),
  replayOf(INJECTION, 'sample-payment-injection'),
  replayOf(MANY_STEPS, 'sample-cache-outage'),
  replayOf(NO_INCIDENT, 'sample-no-incident'),
];

export const SAMPLE_INDEX: readonly ReplayIndexEntry[] = SAMPLE_REPLAYS.map((replay) => ({
  id: replay.id,
  title: replay.title,
  description: replay.description,
  model: replay.model,
  think: replay.think,
  recorded_at: replay.recorded_at,
  outcome: replay.outcome ?? 'error',
  sample: true,
}));
