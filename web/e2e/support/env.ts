/** The part of Node the tests use, so that they need no types package for it. */
declare const process: { env: Readonly<Record<string, string | undefined>> };

export const env = process.env;
