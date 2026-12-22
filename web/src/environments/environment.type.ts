export interface Environment {
  /** True for the static site: no server, so only recorded runs are available. */
  readonly replayOnly: boolean;
}
