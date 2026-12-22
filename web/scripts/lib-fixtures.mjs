// Loads the TypeScript fixtures in plain Node (22.18 or later strips the types itself). The only thing
// Node lacks is finding "./shop" as "./shop.ts", which this small resolve hook adds for our own files.
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, nextResolve) {
    const ours =
      context.parentURL?.startsWith('file:') && !context.parentURL.includes('/node_modules/');
    const bare = /^\.{1,2}\//.test(specifier) && !/\.(ts|mjs|js|json)$/.test(specifier);
    const found = nextResolve(ours && bare ? `${specifier}.ts` : specifier, context);
    // Saying what it is saves Node from guessing (and from warning about it).
    return ours && found.url.endsWith('.ts') ? { ...found, format: 'module-typescript' } : found;
  },
});

export const fixtures = await import('../src/testing/fixtures/index.ts');
