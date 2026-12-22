// `npm run e2e` builds both apps first. Where only `playwright test` runs, build the missing one here.
import { execSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export default function buildMissing() {
  const root = fileURLToPath(new URL('../..', import.meta.url));
  const missing = (dir) => !existsSync(`${root}/dist/${dir}/browser/index.html`);
  const run = (script) => execSync(`npm run ${script}`, { cwd: root, stdio: 'inherit' });
  if (missing('nightshift-web')) run('build');
  if (missing('nightshift-pages')) run('build:pages');
}
