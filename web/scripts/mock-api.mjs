// A stand-in for the Nightshift server, for looking at the UI and for end-to-end tests. It serves a built
// app with the production security headers and the whole /api/v1 surface from the typed fixtures in
// src/testing/fixtures. Node built-ins only; it listens on 127.0.0.1 and nowhere else.
//
//   MOCK_PORT    port, default 4310; 0 picks a free one (the first line of output says which)
//   MOCK_DIST    folder with the built app, default dist/nightshift-web/browser
//   MOCK_STATE   the state to start in (see STATES), default alerting
//   MOCK_OUTCOME how new investigations end (a script key), default resolved
//   MOCK_SPEED   how many times faster than recorded events arrive, default 5; "instant" for no delays
//
// Sign in as vera (viewer), omar (operator) or ash (approver) with the password below. The role names
// work as user names too. POST /__mock/state changes state, outcome and speed while it runs:
//   {"state": "busy", "outcome": "injection", "speed": "instant", "reset": true}
// For tests: "hold": "step.finished#3" stops new investigations after their third finished step (also
// "approval.decided", "fix.applied" ...), "resume": true lets them go on, and "drop": true cuts every open
// event stream once, as a flaky network would.
import { randomBytes, randomUUID } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fixtures as fx } from './lib-fixtures.mjs';

const HOST = '127.0.0.1';
const PORT = Number(process.env.MOCK_PORT ?? 4310);
const ROOT = fileURLToPath(new URL('..', import.meta.url));
const DIST = resolve(ROOT, process.env.MOCK_DIST ?? 'dist/nightshift-web/browser');
const PASSWORD = 'mock-password-123'; // for this mock only
const COOKIE = 'ns_session';
const MAX_BODY = 16_384;
const KEEP_ALIVE_MS = 15_000;

const STATES = {
  healthy: 'nothing is wrong, no alert is firing',
  alerting: 'one critical alert on checkout',
  'many-alerts': 'the cache is down and six alerts are firing',
  empty: 'a healthy shop, no incidents and no alerts',
  offline: 'every API connection is dropped',
  'offline-model': 'the model is missing; starting an investigation answers 503',
  'not-ready': 'the audit log check failed; /ready answers 503',
  busy: 'an investigation is running; starting one or changing the shop answers 409',
  'rate-limited': 'every signed-in request answers 429',
  'session-expired': 'every signed-in request answers 401',
  'stale-proposal': 'approve and reject answer 409 stale_proposal',
  'server-error': 'every signed-in request answers 500',
  slow: 'every API answer takes 3 seconds',
};

const RANK = { viewer: 0, operator: 1, approver: 2 };
const ROLE_OF = Object.fromEntries(
  Object.keys(RANK).flatMap((role) => [
    [role, role],
    [fx.USERNAMES[role], role],
  ]),
);

// ---- State -----------------------------------------------------------------------------------------

let state;
let outcome;
let speed;
/** Where runs stop until "resume": { type, count }, or null. */
let hold = null;
let shop;
let extraTicks;
/** A fault was injected and has not shown yet. */
let pendingFault = false;
/** @type {Map<string, Incident>} */
let incidents;
/** Session ID to { role, csrf }. */
const sessions = new Map();
/** Open event streams, to cut them when the state becomes "offline". */
const streams = new Set();

function parseSpeed(value) {
  if (value === 'instant') return Infinity;
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : null;
}

function parseHold(value) {
  const [, type, count] = /^([a-z.]+)(?:#(\d+))?$/.exec(value) ?? [];
  return type ? { type, count: Number(count ?? 1) } : null;
}

function shopFor(name) {
  if (name === 'healthy' || name === 'empty') return fx.HEALTHY_STATE;
  if (name === 'many-alerts') return fx.CACHE_DOWN_STATE;
  return fx.ALERTING_STATE;
}

/** One incident and what has happened in it so far. */
class Incident {
  constructor(script, { id = script.id, startedBy = 'omar', openedAt = script.openedAt } = {}) {
    this.script = script;
    this.id = id;
    this.startedBy = startedBy;
    this.openedAt = openedAt;
    this.events = [];
    this.listeners = new Set();
    this.timers = new Set();
    /** Events that wait for "resume", and where they start. */
    this.held = null;
  }

  push(event) {
    const next = { ...event, incident_id: this.id, seq: this.events.length };
    this.events.push(next);
    for (const listener of this.listeners) listener(next);
    if (next.type === 'verification.finished' && this.script.stateAfter) {
      shop = this.script.stateAfter;
      extraTicks = 0;
    }
  }

  /** Emits events with the recorded gaps between them, divided by the speed; `from` is where to start. */
  play(events, from = 0) {
    const start = this.events.at(-1)?.at_ms ?? 0;
    let previous = from;
    let wait = 0;
    const free = this.freeToPlay(events);
    if (free < events.length) {
      this.held = { events: events.slice(free), from: events[free - 1]?.at_ms ?? from };
      events = events.slice(0, free);
    }
    for (const event of events) {
      wait += (event.at_ms - previous) / speed;
      previous = event.at_ms;
      const next = { ...event, at_ms: Math.round(start + wait) };
      if (wait <= 0) {
        this.push(next);
        continue;
      }
      const timer = setTimeout(() => {
        this.timers.delete(timer);
        this.push(next);
      }, wait);
      this.timers.add(timer);
    }
  }

  /** How many of these events may play before the hold. */
  freeToPlay(events) {
    if (!hold) return events.length;
    let left = hold.count - this.events.filter((event) => event.type === hold.type).length;
    if (left <= 0) return 0;
    const last = events.findIndex((event) => event.type === hold.type && --left === 0);
    return last < 0 ? events.length : last + 1;
  }

  resume() {
    const { held } = this;
    this.held = null;
    if (held) this.play(held.events, held.from);
  }

  stop() {
    this.held = null;
    this.timers.forEach(clearTimeout);
    this.timers.clear();
  }

  get record() {
    return {
      ...fx.recordOf(this.script, this.events),
      id: this.id,
      started_by: this.startedBy,
      opened_at: this.openedAt,
    };
  }

  get closed() {
    return this.events.at(-1)?.type === 'incident.closed';
  }
}

/** One finished incident per outcome, and one that waits for a decision. */
function pastIncidents() {
  const list = fx.SCRIPTS.map((script) => {
    const waiting = script.key === 'injection';
    const lastAt = waiting ? fx.eventsUntil(script, 'approval.requested').at(-1).at_ms : 0;
    // The waiting one was opened just now, or its clock would show days.
    const openedAt = waiting ? new Date(Date.now() - lastAt).toISOString() : script.openedAt;
    const incident = new Incident(script, { openedAt });
    const events = waiting
      ? fx.eventsUntil(script, 'approval.requested')
      : script.key === 'rejected'
        ? fx.rejectionEvents(script, 'ash', fx.REJECTION_NOTE)
        : script.events;
    incident.events = [...events];
    return incident;
  });
  return new Map(list.map((incident) => [incident.id, incident]));
}

function setState(next) {
  state = next;
  shop = shopFor(next);
  extraTicks = 0;
  pendingFault = false;
  if (next === 'offline') streams.forEach((res) => res.destroy());
  if (next === 'empty') {
    incidents.forEach((incident) => incident.stop());
    incidents = new Map();
  }
}

function reset() {
  incidents?.forEach((incident) => incident.stop());
  incidents = pastIncidents();
  sessions.clear();
  outcome = process.env.MOCK_OUTCOME ?? 'resolved';
  speed = parseSpeed(process.env.MOCK_SPEED ?? '5') ?? 5;
  hold = null;
  streams.forEach((res) => res.destroy());
  setState(process.env.MOCK_STATE ?? 'alerting');
}

const running = () =>
  [...incidents.values()].some((i) => !i.closed && i.record.status !== 'awaiting_approval');

/** The fixture shop moved forward by the ticks the person advanced. */
function currentShop() {
  if (extraTicks === 0) return shop;
  const tick = shop.tick + extraTicks;
  const minutes = (8 * 60 + tick) % (24 * 60);
  const two = (n) => String(n).padStart(2, '0');
  return { ...shop, tick, clock: `${two(Math.floor(minutes / 60))}:${two(minutes % 60)}` };
}

// ---- Answers ---------------------------------------------------------------------------------------

const PAGE_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; " +
  "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'";

const COMMON_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Permissions-Policy':
    'accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Resource-Policy': 'same-origin',
  'X-Frame-Options': 'DENY',
};

const API_HEADERS = {
  ...COMMON_HEADERS,
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
  'Cache-Control': 'no-store',
};

/** Ends the request with an error envelope. */
class Refusal extends Error {
  constructor(code, { message, fields, headers } = {}) {
    super(code);
    this.code = code;
    this.options = { message, fields };
    this.headers = headers ?? {};
  }
}

function send(res, status, body, headers = {}) {
  const text = body === undefined ? '' : JSON.stringify(body);
  res.writeHead(status, {
    ...API_HEADERS,
    ...(text ? { 'Content-Type': 'application/json' } : {}),
    'Content-Length': Buffer.byteLength(text),
    ...headers,
  });
  res.end(text);
}

function refuse(res, refusal) {
  const envelope = fx.errorEnvelope(refusal.code, {
    ...refusal.options,
    requestId: res.getHeader('X-Request-ID'),
  });
  send(res, fx.ERRORS[refusal.code].status, envelope, refusal.headers);
}

async function readJson(req) {
  if (!/^application\/json\b/.test(req.headers['content-type'] ?? '')) {
    throw new Refusal('unsupported_media_type');
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY) throw new Refusal('payload_too_large');
    chunks.push(chunk);
  }
  try {
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
    if (typeof body === 'object' && body !== null && !Array.isArray(body)) return body;
  } catch {
    // Answered below.
  }
  throw new Refusal('validation_error', { fields: { body: 'Not valid JSON.' } });
}

function sessionId(req) {
  const match = new RegExp(`(?:^|;\\s*)${COOKIE}=([^;]+)`).exec(req.headers.cookie ?? '');
  return match?.[1] ?? '';
}

/** The checks every signed-in route makes, in the server's order. */
function authorize(req, needed) {
  if (state === 'session-expired') {
    sessions.clear();
    throw new Refusal('unauthenticated');
  }
  const session = sessions.get(sessionId(req));
  if (!session) throw new Refusal('unauthenticated');
  if (state === 'rate-limited')
    throw new Refusal('rate_limited', { headers: { 'Retry-After': '30' } });
  if (state === 'server-error') throw new Refusal('internal');
  if (req.method === 'POST') {
    const origin = req.headers.origin;
    if (
      req.headers['x-csrf-token'] !== session.csrf ||
      (origin && origin !== `http://${req.headers.host}`)
    ) {
      throw new Refusal('csrf_failed');
    }
  }
  if (RANK[session.role] < RANK[needed]) throw new Refusal('forbidden');
  return session;
}

function invalid(fields) {
  throw new Refusal('validation_error', { fields });
}

function onlyKeys(body, allowed) {
  const extra = Object.keys(body).filter((key) => !allowed.includes(key));
  if (extra.length > 0) invalid(Object.fromEntries(extra.map((key) => [key, 'Unknown field.'])));
}

function checkFault(body) {
  onlyKeys(body, ['type', 'target', 'params', 'delay_ticks']);
  const type = fx.FAULT_TYPES.find((t) => t.type === body.type);
  if (!type) invalid({ type: 'Pick one of the listed values.' });
  const fields = {};
  if (!type.targets.includes(body.target))
    fields.target = 'Not a valid target for this fault type.';
  const delay = body.delay_ticks ?? 0;
  if (!Number.isInteger(delay) || delay < 0 || delay > 120) {
    fields.delay_ticks = 'Must be a whole number from 0 to 120.';
  }
  for (const [name, value] of Object.entries(body.params ?? {})) {
    const def = type.params.find((p) => p.name === name);
    if (!def) fields[`params.${name}`] = 'Not a parameter of this fault type.';
    else if (def.type === 'number') {
      if (typeof value !== 'number' || value < def.min || value > def.max) {
        fields[`params.${name}`] = `Must be a number from ${def.min} to ${def.max}.`;
      }
    } else if (def.type === 'flag') {
      if (!def.options.includes(value)) fields[`params.${name}`] = 'Pick one of the listed values.';
    } else if (!/^v\d+\.\d+\.\d+$/.test(value)) {
      fields[`params.${name}`] = 'Must look like v1.2.3.';
    }
  }
  if (Object.keys(fields).length > 0) invalid(fields);
}

function refuseWhileBusy() {
  if (state === 'busy' || running()) throw new Refusal('busy');
}

function incidentOr404(id) {
  const incident = incidents.get(id);
  if (!incident) throw new Refusal('not_found');
  return incident;
}

function decide(incident, session, body, decision) {
  onlyKeys(body, ['proposal_sha256', 'note']);
  if (!/^[0-9a-f]{64}$/.test(body.proposal_sha256 ?? ''))
    invalid({ proposal_sha256: 'Not a valid hash.' });
  if (body.note !== undefined && (typeof body.note !== 'string' || body.note.length > 500)) {
    invalid({ note: 'At most 500 characters.' });
  }
  const before = incident.record;
  if (before.status !== 'awaiting_approval') throw new Refusal('wrong_state');
  if (state === 'stale-proposal' || before.proposal_sha256 !== body.proposal_sha256) {
    throw new Refusal('stale_proposal');
  }
  const { script } = incident;
  const events =
    decision === 'approved' ? script.events : fx.rejectionEvents(script, session.username);
  const rest = events.slice(events.findIndex((e) => e.type === 'approval.decided'));
  const [decided, ...after] = rest;
  // The decision itself is here at once, with the real person in it.
  incident.push({
    ...decided,
    at_ms: Math.max(incident.events.at(-1).at_ms + 1, Date.now() - Date.parse(incident.openedAt)),
    data: {
      ...decided.data,
      by: session.username,
      role: session.role,
      note: body.note ?? null,
      at: new Date().toISOString(),
    },
  });
  incident.play(after, decided.at_ms);
  return incident.record;
}

function stream(req, res, incident) {
  res.writeHead(200, {
    ...API_HEADERS,
    'Content-Type': 'text/event-stream; charset=utf-8',
    'X-Accel-Buffering': 'no',
  });
  res.flushHeaders(); // the real server also answers before there is an event to send
  const write = (event) => {
    res.write(`event: ${event.type}\nid: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`);
    if (event.type === 'incident.closed') res.end();
  };
  const last = Number(req.headers['last-event-id'] ?? -1);
  incident.events.filter((event) => event.seq > last).forEach(write);
  if (incident.closed) {
    res.end();
    return;
  }
  incident.listeners.add(write);
  streams.add(res);
  const alive = setInterval(() => res.write(': keep-alive\n\n'), KEEP_ALIVE_MS);
  res.on('close', () => {
    clearInterval(alive);
    incident.listeners.delete(write);
    streams.delete(res);
  });
}

// ---- Routes ----------------------------------------------------------------------------------------

const routes = {
  'GET /health': (_req, res) => send(res, 200, { status: 'ok' }),

  'GET /ready': (_req, res) => {
    if (state === 'not-ready') send(res, 503, fx.NOT_READY);
    else send(res, 200, state === 'offline-model' ? fx.READY_MODEL_MISSING : fx.READY);
  },

  'POST /auth/login': async (req, res) => {
    const body = await readJson(req);
    if (state === 'rate-limited')
      throw new Refusal('rate_limited', { headers: { 'Retry-After': '30' } });
    const role = Object.hasOwn(ROLE_OF, body.username) ? ROLE_OF[body.username] : undefined;
    if (!role || body.password !== PASSWORD) {
      throw new Refusal('unauthenticated', { message: 'The username or password is not right.' });
    }
    if (state === 'session-expired') setState('alerting'); // signing in again helps
    const id = randomBytes(32).toString('base64url');
    const session = { ...fx.sessionFor(role), csrf_token: randomBytes(24).toString('base64url') };
    sessions.set(id, {
      role,
      username: session.user.username,
      csrf: session.csrf_token,
      info: session,
    });
    send(res, 200, session, { 'Set-Cookie': `${COOKIE}=${id}; Path=/; HttpOnly; SameSite=Strict` });
  },

  'POST /auth/logout': (req, res) => {
    authorize(req, 'viewer');
    sessions.delete(sessionId(req));
    send(res, 204, undefined, {
      'Set-Cookie': `${COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0`,
    });
  },

  'GET /auth/session': (req, res) => {
    if (state === 'session-expired') sessions.clear();
    send(res, 200, sessions.has(sessionId(req)) ? authorize(req, 'viewer').info : null);
  },

  'GET /scenarios': (req, res) => {
    authorize(req, 'viewer');
    send(res, 200, fx.SCENARIOS);
  },

  'GET /fault-types': (req, res) => {
    authorize(req, 'viewer');
    send(res, 200, fx.FAULT_TYPES);
  },

  'GET /state': (req, res) => {
    authorize(req, 'viewer');
    send(res, 200, currentShop());
  },

  'POST /sim/reset': async (req, res) => {
    authorize(req, 'operator');
    const body = await readJson(req);
    onlyKeys(body, ['scenario_id', 'seed']);
    refuseWhileBusy();
    if (body.scenario_id && !fx.SCENARIOS.some((s) => s.id === body.scenario_id)) {
      throw new Refusal('not_found', { message: 'No scenario with that ID.' });
    }
    extraTicks = 0;
    if (!body.scenario_id || body.scenario_id === 's41-checkout-felt-slow') shop = fx.HEALTHY_STATE;
    else shop = body.scenario_id === 's16-many-alerts' ? fx.CACHE_DOWN_STATE : fx.ALERTING_STATE;
    send(res, 200, { ...currentShop(), scenario_id: body.scenario_id ?? null });
  },

  'POST /sim/faults': async (req, res) => {
    authorize(req, 'operator');
    const body = await readJson(req);
    refuseWhileBusy();
    checkFault(body);
    pendingFault = true;
    send(res, 200, currentShop());
  },

  'POST /sim/advance': async (req, res) => {
    authorize(req, 'operator');
    const body = await readJson(req);
    onlyKeys(body, ['ticks']);
    if (!Number.isInteger(body.ticks) || body.ticks < 1 || body.ticks > 60) {
      invalid({ ticks: 'Must be a whole number from 1 to 60.' });
    }
    refuseWhileBusy();
    extraTicks += body.ticks;
    if (pendingFault && extraTicks >= 5 && shop.alerts.length === 0) {
      shop = fx.ALERTING_STATE; // an injected fault shows after five minutes
      extraTicks = 0;
      pendingFault = false;
    }
    send(res, 200, currentShop());
  },

  'POST /incidents': async (req, res) => {
    const session = authorize(req, 'operator');
    const body = await readJson(req);
    onlyKeys(body, ['alert_id', 'note']);
    if (state === 'offline-model') throw new Refusal('model_unavailable');
    refuseWhileBusy();
    if (body.alert_id && !currentShop().alerts.some((alert) => alert.id === body.alert_id)) {
      throw new Refusal('not_found', { message: 'That alert is not firing.' });
    }
    const script = fx.SCRIPTS.find((s) => s.key === outcome) ?? fx.RESOLVED;
    const incident = new Incident(script, {
      id: `inc-${randomBytes(6).toString('hex')}`,
      startedBy: session.username,
      openedAt: new Date().toISOString(),
    });
    incidents = new Map([[incident.id, incident], ...incidents]);
    incident.play(fx.eventsUntil(script, 'approval.requested'));
    send(res, 202, { incident_id: incident.id });
  },

  'GET /incidents': (req, res) => {
    authorize(req, 'viewer');
    const list = [...incidents.values()].map((incident) => fx.summaryOf(incident.record));
    send(
      res,
      200,
      list.sort((a, b) => b.opened_at.localeCompare(a.opened_at)),
    );
  },

  'GET /incidents/:id': (req, res, id) => {
    authorize(req, 'viewer');
    send(res, 200, incidentOr404(id).record);
  },

  'GET /incidents/:id/events': (req, res, id) => {
    authorize(req, 'viewer');
    stream(req, res, incidentOr404(id));
  },

  'POST /incidents/:id/approve': async (req, res, id) => {
    const session = authorize(req, 'approver');
    send(res, 200, decide(incidentOr404(id), session, await readJson(req), 'approved'));
  },

  'POST /incidents/:id/reject': async (req, res, id) => {
    const session = authorize(req, 'approver');
    send(res, 200, decide(incidentOr404(id), session, await readJson(req), 'rejected'));
  },

  'GET /incidents/:id/postmortem': (req, res, id) => {
    authorize(req, 'viewer');
    const { postmortem } = incidentOr404(id).record;
    if (!postmortem)
      throw new Refusal('not_found', { message: 'The postmortem is not ready yet.' });
    send(res, 200, { markdown: postmortem.markdown, postmortem });
  },

  'GET /audit': (req, res) => {
    authorize(req, 'approver');
    send(res, 200, fx.AUDIT_ENTRIES);
  },
};

function match(method, path) {
  const exact = routes[`${method} ${path}`];
  if (exact) return [exact];
  const [, id, rest] = /^\/incidents\/([^/]+)(\/[a-z]+)?$/.exec(path) ?? [];
  if (!id) return null;
  const route = routes[`${method} /incidents/:id${rest ?? ''}`];
  return route ? [route, decodeURIComponent(id)] : null;
}

async function handleApi(req, res, path) {
  if (state === 'offline') {
    req.socket.destroy();
    return;
  }
  if (state === 'slow') await new Promise((done) => setTimeout(done, 3_000));
  const found = match(req.method, path);
  if (!found) throw new Refusal('not_found', { message: 'Nothing is at this address.' });
  await found[0](req, res, found[1]);
}

async function handleMock(req, res) {
  if (req.method === 'POST') {
    const body = await readJson(req);
    if (body.state !== undefined && !Object.hasOwn(STATES, body.state)) {
      invalid({ state: `One of: ${Object.keys(STATES).join(', ')}` });
    }
    if (body.outcome !== undefined && !fx.SCRIPTS.some((s) => s.key === body.outcome)) {
      invalid({ outcome: `One of: ${fx.SCRIPTS.map((s) => s.key).join(', ')}` });
    }
    if (body.speed !== undefined && parseSpeed(body.speed) === null) {
      invalid({ speed: 'A number above 0, or "instant".' });
    }
    if (body.hold !== undefined && body.hold !== null && !parseHold(body.hold)) {
      invalid({ hold: 'An event type, with "#2" for the second one, or null.' });
    }
    if (body.reset) reset();
    if (body.state !== undefined) setState(body.state);
    if (body.outcome !== undefined) outcome = body.outcome;
    if (body.speed !== undefined) speed = parseSpeed(body.speed);
    if (body.hold !== undefined) hold = body.hold === null ? null : parseHold(body.hold);
    if (body.resume) {
      hold = null;
      incidents.forEach((incident) => incident.resume());
    }
    if (body.drop) streams.forEach((res) => res.destroy());
  }
  send(res, 200, {
    state,
    outcome,
    speed: speed === Infinity ? 'instant' : speed,
    states: STATES,
    outcomes: fx.SCRIPTS.map((script) => ({ key: script.key, id: script.id })),
  });
}

// ---- The built app ---------------------------------------------------------------------------------

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json',
  '.woff2': 'font/woff2',
  '.svg': 'image/svg+xml',
  '.txt': 'text/plain; charset=utf-8',
};

async function serveApp(req, res, path) {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.writeHead(405, { ...COMMON_HEADERS, Allow: 'GET, HEAD' }).end();
    return;
  }
  let file = resolve(DIST, `.${decodeURIComponent(path)}`);
  const inside = file === DIST || file.startsWith(DIST + sep);
  const info = inside ? await stat(file).catch(() => null) : null;
  if (!info?.isFile()) {
    if (extname(path) || !inside) {
      res.writeHead(404, { ...COMMON_HEADERS, 'Content-Type': TYPES['.txt'] }).end('Not found');
      return;
    }
    file = resolve(DIST, 'index.html'); // client routes
    if (!(await stat(file).catch(() => null))) {
      res
        .writeHead(404, { ...COMMON_HEADERS, 'Content-Type': TYPES['.txt'] })
        .end('No built app here. Run "npm run build" first.');
      return;
    }
  }
  const hashed = /-[\w-]{8}\.\w+$/.test(file) && !file.endsWith('.html');
  res.writeHead(200, {
    ...COMMON_HEADERS,
    'Content-Security-Policy': PAGE_CSP,
    'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream',
    'Cache-Control': hashed ? 'public, max-age=31536000, immutable' : 'no-cache',
  });
  if (req.method === 'HEAD') res.end();
  else createReadStream(file).pipe(res);
}

// ---- Server ----------------------------------------------------------------------------------------

reset();
if (!Object.hasOwn(STATES, state)) {
  process.stderr.write(
    `Unknown MOCK_STATE "${state}". One of: ${Object.keys(STATES).join(', ')}\n`,
  );
  process.exit(1);
}

const server = createServer(async (req, res) => {
  res.setHeader('X-Request-ID', randomUUID());
  try {
    const { pathname } = new URL(req.url ?? '/', `http://${HOST}`);
    if (pathname === '/__mock/state') await handleMock(req, res);
    else if (pathname.startsWith('/api/v1/')) await handleApi(req, res, pathname.slice(7));
    else if (pathname.startsWith('/api/')) throw new Refusal('not_found');
    else await serveApp(req, res, pathname);
  } catch (error) {
    if (res.headersSent) res.destroy();
    else if (error instanceof Refusal) refuse(res, error);
    else if (error instanceof URIError) refuse(res, new Refusal('not_found'));
    else {
      process.stderr.write(`${error?.stack ?? error}\n`);
      refuse(res, new Refusal('internal'));
    }
  }
});

server.listen(PORT, HOST, () => {
  process.stdout.write(
    `Mock Nightshift on http://${HOST}:${server.address().port} (state: ${state})\n`,
  );
});
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    server.closeAllConnections();
    server.close(() => process.exit(0));
  });
}
