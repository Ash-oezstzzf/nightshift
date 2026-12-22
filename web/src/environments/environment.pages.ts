import type { Environment } from './environment.type';

/** Static hosting (GitHub Pages): recorded runs only, never a request to a server API. */
export const environment: Environment = { replayOnly: true };
