import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import {
  ALERTING_STATE,
  NOT_READY,
  REQUEST_ID,
  errorEnvelope,
  sessionFor,
} from '../../testing/fixtures';
import { ApiClient, toProblem } from './api-client';
import { ApiProblem, type ProblemCode, describeProblem, forbiddenText } from './api-problem';

describe('ApiClient', () => {
  let api: ApiClient;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(ApiClient);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  async function failure(call: Promise<unknown>): Promise<ApiProblem> {
    const error: unknown = await call.then(
      () => null,
      (e: unknown) => e,
    );
    if (!(error instanceof ApiProblem)) throw new Error('expected an ApiProblem');
    return error;
  }

  it.each<[string, () => Promise<unknown>, string, string, unknown]>([
    ['health', () => api.health(), 'GET', '/health', null],
    ['session', () => api.session(), 'GET', '/auth/session', null],
    [
      'login',
      () => api.login({ username: 'ash', password: 'p' }),
      'POST',
      '/auth/login',
      { username: 'ash', password: 'p' },
    ],
    ['logout', () => api.logout(), 'POST', '/auth/logout', {}],
    ['scenarios', () => api.scenarios(), 'GET', '/scenarios', null],
    ['faultTypes', () => api.faultTypes(), 'GET', '/fault-types', null],
    ['state', () => api.state(), 'GET', '/state', null],
    ['resetShop', () => api.resetShop(), 'POST', '/sim/reset', {}],
    [
      'injectFault',
      () => api.injectFault({ type: 'cache_outage', target: 'redis' }),
      'POST',
      '/sim/faults',
      { type: 'cache_outage', target: 'redis' },
    ],
    ['advance', () => api.advance(5), 'POST', '/sim/advance', { ticks: 5 }],
    ['startIncident', () => api.startIncident({}), 'POST', '/incidents', {}],
    ['incidents', () => api.incidents(), 'GET', '/incidents', null],
    ['incident', () => api.incident('inc-1/../x'), 'GET', '/incidents/inc-1%2F..%2Fx', null],
    [
      'approve',
      () => api.approve('i', { proposal_sha256: 'h' }),
      'POST',
      '/incidents/i/approve',
      { proposal_sha256: 'h' },
    ],
    [
      'reject',
      () => api.reject('i', { proposal_sha256: 'h', note: 'no' }),
      'POST',
      '/incidents/i/reject',
      { proposal_sha256: 'h', note: 'no' },
    ],
    ['postmortem', () => api.postmortem('i'), 'GET', '/incidents/i/postmortem', null],
    ['audit', () => api.audit(20), 'GET', '/audit?limit=20', null],
  ])('%s calls its route', async (_name, call, method, path, body) => {
    const answer = call();
    const request = http.expectOne(`/api/v1${path}`);
    expect(request.request.method).toBe(method);
    expect(request.request.body).toEqual(body);
    request.flush({});
    await answer;
  });

  it('returns the body of a good answer', async () => {
    const answer = api.state();
    http.expectOne('/api/v1/state').flush(ALERTING_STATE);
    expect((await answer).clock).toBe('09:35');
  });

  it('turns an error envelope into a typed problem', async () => {
    const answer = failure(api.injectFault({ type: 'bad_deploy', target: 'redis' }));
    http
      .expectOne('/api/v1/sim/faults')
      .flush(errorEnvelope('validation_error', { fields: { target: 'Not a valid target.' } }), {
        status: 422,
        statusText: 'Unprocessable',
      });
    const problem = await answer;
    expect(problem).toMatchObject({
      status: 422,
      code: 'validation_error',
      requestId: REQUEST_ID,
      fields: { target: 'Not a valid target.' },
      retryAfterS: null,
    });
  });

  it('names a field without its place in the request, the way the forms know it', async () => {
    const answer = failure(api.startIncident({ note: 'x' }));
    const fields = { 'body.note': 'Too long.', 'params.version': 'Must look like v1.2.3.' };
    http.expectOne('/api/v1/incidents').flush(errorEnvelope('validation_error', { fields }), {
      status: 422,
      statusText: 'Unprocessable',
    });
    expect((await answer).fields).toEqual({
      note: 'Too long.',
      'params.version': 'Must look like v1.2.3.',
    });
  });

  it('keeps Retry-After of a rate limit', async () => {
    const answer = failure(api.state());
    http.expectOne('/api/v1/state').flush(errorEnvelope('rate_limited'), {
      status: 429,
      statusText: 'Too Many Requests',
      headers: { 'Retry-After': '30' },
    });
    const problem = await answer;
    expect(problem.retryAfterS).toBe(30);
    expect(describeProblem(problem).action).toBe('Wait 30 seconds, then try again.');
  });

  it('calls a network failure and a bare gateway error offline', async () => {
    const first = failure(api.state());
    http.expectOne('/api/v1/state').error(new ProgressEvent('error'));
    expect((await first).code).toBe('offline');

    const second = failure(api.state());
    http.expectOne('/api/v1/state').flush('Bad gateway', { status: 502, statusText: 'x' });
    expect((await second).code).toBe('offline');
  });

  it('does not trust an answer that is not an envelope', async () => {
    const answer = failure(api.state());
    http
      .expectOne('/api/v1/state')
      .flush(
        { error: { code: 'made_up', message: '<b>x</b>' } },
        { status: 500, statusText: 'x', headers: { 'X-Request-ID': 'abc' } },
      );
    expect(await answer).toMatchObject({ status: 500, code: 'unknown', requestId: 'abc' });
    expect(toProblem(new Error('x')).code).toBe('unknown');
  });

  it('reads /ready from a 503 too, but not from an error', async () => {
    const answer = api.ready();
    http.expectOne('/api/v1/ready').flush(NOT_READY, { status: 503, statusText: 'x' });
    expect((await answer).status).toBe('not_ready');

    const down = failure(api.ready());
    http.expectOne('/api/v1/ready').error(new ProgressEvent('error'));
    expect((await down).code).toBe('offline');
  });

  it('has words for every problem', () => {
    const codes: ProblemCode[] = [
      'validation_error',
      'unauthenticated',
      'forbidden',
      'csrf_failed',
      'not_found',
      'busy',
      'stale_proposal',
      'wrong_state',
      'rate_limited',
      'payload_too_large',
      'unsupported_media_type',
      'model_unavailable',
      'internal',
      'offline',
      'bad_recording',
      'unknown',
    ];
    for (const code of codes) {
      const words = describeProblem(new ApiProblem({ status: 0, code, message: 'Server text.' }));
      expect(words.what).toMatch(/\.$/);
      expect(words.action).toMatch(/\.$/);
      expect(words.what + words.action).not.toContain('!');
    }
    expect(forbiddenText('viewer', 'approve fixes', 'approver')).toBe(
      "Your role (viewer) can't approve fixes. Ask someone with the approver role.",
    );
    expect(sessionFor('viewer').user.role).toBe('viewer');
  });
});
