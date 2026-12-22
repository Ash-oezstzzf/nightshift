// The two servers of the end-to-end tests. Plain Node, like the scripts folder.
import { spawn } from 'node:child_process';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));

/** Starts a mock API of its own on a free port. */
export async function startMock() {
  const child = spawn(process.execPath, ['scripts/mock-api.mjs'], {
    cwd: ROOT,
    env: { ...process.env, MOCK_PORT: '0' },
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  const url = await new Promise((done, fail) => {
    let output = '';
    child.stdout.on('data', (chunk) => {
      output += chunk;
      const match = /http:\/\/[\d.]+:\d+/.exec(output);
      if (match) done(match[0]);
    });
    child.once('error', fail);
    child.once('exit', (code) => fail(new Error(`The mock API stopped (${code}): ${output}`)));
  });
  return { url, stop: () => void child.kill() };
}

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json',
  '.woff2': 'font/woff2',
  '.svg': 'image/svg+xml',
};
const BASE = '/nightshift/';

/**
 * Serves the pages build the way GitHub Pages does: under its base path, without any security header (the
 * policy is in the page), and with 404.html and status 404 for every address without a file.
 */
export async function startPages() {
  const dist = resolve(ROOT, 'dist/nightshift-pages/browser');
  const server = createServer(async (req, res) => {
    const { pathname } = new URL(req.url ?? '/', 'http://localhost');
    const name = pathname === BASE ? 'index.html' : pathname.slice(BASE.length);
    let file = resolve(dist, name);
    const found =
      pathname.startsWith(BASE) &&
      file.startsWith(dist + sep) &&
      (await stat(file).catch(() => null))?.isFile();
    if (!found) file = resolve(dist, '404.html');
    res.writeHead(found ? 200 : 404, {
      'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream',
    });
    createReadStream(file).pipe(res);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  return {
    url: `http://127.0.0.1:${server.address().port}${BASE}`,
    stop: () => {
      server.closeAllConnections();
      server.close();
    },
  };
}
