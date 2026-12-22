// The real server for `npm run e2e:real`: development mode, no model, and its state in a temporary folder
// that is removed at the end. Needs Python with the project installed:
//
//   NIGHTSHIFT_PYTHON   that Python; default ../.venv, then "python"
import { spawn, spawnSync } from 'node:child_process';
import { createWriteStream, existsSync } from 'node:fs';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../../..', import.meta.url));
const PORTS = { first: 8200, last: 8299 };
/** Nothing listens on the discard port, so the model is always missing. */
const NO_MODEL = 'http://127.0.0.1:9';
const START_MS = 60_000;

function findPython() {
  const own = ['.venv/Scripts/python.exe', '.venv/bin/python'].map((path) => join(ROOT, path));
  return process.env.NIGHTSHIFT_PYTHON || own.find((path) => existsSync(path)) || 'python';
}

function isFree(port) {
  return new Promise((done) => {
    const probe = createServer();
    probe.once('error', () => done(false));
    probe.listen(port, '127.0.0.1', () => probe.close(() => done(true)));
  });
}

async function freePort() {
  for (let port = PORTS.first; port <= PORTS.last; port++) if (await isFree(port)) return port;
  throw new Error(`No free port from ${PORTS.first} to ${PORTS.last}`);
}

/** Only our own settings: none of the person's NIGHTSHIFT_ variables may reach this server. */
function environment(folder, port) {
  const inherited = Object.entries(process.env).filter(([name]) => !/^NIGHTSHIFT_/i.test(name));
  return {
    ...Object.fromEntries(inherited),
    NIGHTSHIFT_ENV: 'development',
    NIGHTSHIFT_HOST: '127.0.0.1',
    NIGHTSHIFT_PORT: String(port),
    NIGHTSHIFT_USERS_FILE: join(folder, 'users.json'),
    NIGHTSHIFT_AUDIT_LOG: join(folder, 'audit.jsonl'),
    NIGHTSHIFT_WEB_DIST: join(ROOT, 'web/dist/nightshift-web/browser'),
    OLLAMA_URL: NO_MODEL,
    PYTHONDONTWRITEBYTECODE: '1',
  };
}

function stopTree(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  // On Windows the Python of a virtual environment starts the real one as its child.
  if (process.platform === 'win32') spawnSync('taskkill', ['/T', '/F', '/PID', String(child.pid)]);
  else child.kill('SIGTERM');
}

export async function startReal() {
  const python = findPython();
  const folder = await mkdtemp(join(tmpdir(), 'nightshift-e2e-'));
  const port = await freePort();
  const url = `http://127.0.0.1:${port}`;
  const env = environment(folder, port);
  const logFile = join(folder, 'server.log');
  const child = spawn(python, ['-m', 'nightshift.api'], {
    cwd: folder,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let failure = null;
  child.once('error', (error) => (failure = error));
  const ended = new Promise((done) => child.once('close', done));
  const log = createWriteStream(logFile);
  child.stdout.pipe(log, { end: false });
  child.stderr.pipe(log, { end: false });

  const stop = async () => {
    stopTree(child);
    if (!failure) await ended;
    await new Promise((done) => log.end(done));
    await rm(folder, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  };

  const deadline = Date.now() + START_MS;
  while (!(await fetch(`${url}/api/v1/health`).catch(() => null))?.ok) {
    if (failure || child.exitCode !== null || Date.now() > deadline) {
      const output = await readFile(logFile, 'utf8').catch(() => '');
      await stop();
      throw new Error(`The server did not start with ${python}. ${failure ?? ''}\n${output}`);
    }
    await new Promise((done) => setTimeout(done, 250));
  }

  return {
    url,
    stop,
    /** Adds a person as an administrator does. The password is temporary. */
    addUser(name, role, password) {
      const args = ['-m', 'nightshift.security', 'users', 'add', name, '--role', role];
      const { status, stderr } = spawnSync(python, [...args, '--password-stdin'], {
        cwd: folder,
        env,
        input: `${password}\n`,
        encoding: 'utf8',
      });
      if (status !== 0) throw new Error(`Could not add ${name}: ${stderr}`);
    },
  };
}
