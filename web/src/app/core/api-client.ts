import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, firstValueFrom } from 'rxjs';
import { ApiProblem, isErrorEnvelope } from './api-problem';
import type {
  AuditEntry,
  DecisionRequest,
  FaultRequest,
  FaultTypeInfo,
  HealthInfo,
  IncidentRecord,
  IncidentSummary,
  LoginRequest,
  PasswordRequest,
  PostmortemResponse,
  ReadyStatus,
  ResetRequest,
  Scenario,
  SessionInfo,
  SimState,
  StartIncidentRequest,
  StartIncidentResponse,
} from './api-types';

/** Root-relative on purpose: the API is always on the page's own origin. */
export const API_BASE = '/api/v1';

/** A gateway answer without our envelope means the server behind the proxy is down. */
const GATEWAY_STATUSES: readonly number[] = [502, 503, 504];

/** Errors in the shape of a request are named by place, "body.note"; the forms know them as "note". */
function fieldNames(fields: Readonly<Record<string, string>> = {}): Record<string, string> {
  return Object.fromEntries(
    Object.entries(fields).map(([path, message]) => [path.replace(/^body\./, ''), message]),
  );
}

export function toProblem(error: unknown): ApiProblem {
  if (error instanceof ApiProblem) return error;
  if (!(error instanceof HttpErrorResponse)) {
    return new ApiProblem({ status: 0, code: 'unknown', message: 'Unexpected failure.' });
  }
  const headerId = error.headers.get('X-Request-ID');
  const retryAfter = Number(error.headers.get('Retry-After'));
  const retryAfterS = Number.isFinite(retryAfter) && retryAfter > 0 ? Math.ceil(retryAfter) : null;
  const body: unknown = error.error;
  if (isErrorEnvelope(body)) {
    return new ApiProblem({
      status: error.status,
      code: body.error.code,
      message: body.error.message,
      requestId: body.error.request_id || headerId,
      fields: fieldNames(body.error.fields),
      retryAfterS,
    });
  }
  if (error.status === 0 || GATEWAY_STATUSES.includes(error.status)) {
    return new ApiProblem({
      status: error.status,
      code: 'offline',
      message: "Can't reach the Nightshift server.",
      requestId: headerId,
      retryAfterS,
    });
  }
  return new ApiProblem({
    status: error.status,
    code: 'unknown',
    message: 'The server sent an answer this app does not understand.',
    requestId: headerId,
    retryAfterS,
  });
}

function isReadyStatus(body: unknown): body is ReadyStatus {
  return typeof body === 'object' && body !== null && 'status' in body && 'checks' in body;
}

/** One typed method per route of SPEC section 10. Every method rejects with an {@link ApiProblem}. */
@Injectable({ providedIn: 'root' })
export class ApiClient {
  private readonly http = inject(HttpClient);

  health(): Promise<HealthInfo> {
    return this.get('/health');
  }

  /** Resolves for "not ready" too: that 503 carries the same body, and it is an answer. */
  async ready(): Promise<ReadyStatus> {
    try {
      return await firstValueFrom(this.http.get<ReadyStatus>(`${API_BASE}/ready`));
    } catch (error) {
      if (error instanceof HttpErrorResponse && isReadyStatus(error.error)) return error.error;
      throw toProblem(error);
    }
  }

  login(body: LoginRequest): Promise<SessionInfo> {
    return this.post('/auth/login', body);
  }

  async logout(): Promise<void> {
    await this.post<null>('/auth/logout', {});
  }

  /** Null when nobody is signed in. */
  session(): Promise<SessionInfo | null> {
    return this.get('/auth/session');
  }

  /** Every other session of the person ends; the answer is this browser's new one. */
  changePassword(body: PasswordRequest): Promise<SessionInfo> {
    return this.post('/auth/password', body);
  }

  scenarios(): Promise<Scenario[]> {
    return this.get('/scenarios');
  }

  faultTypes(): Promise<FaultTypeInfo[]> {
    return this.get('/fault-types');
  }

  state(): Promise<SimState> {
    return this.get('/state');
  }

  /** With a scenario the shop runs to its alert; with none it is healthy. */
  resetShop(body: ResetRequest = {}): Promise<SimState> {
    return this.post('/sim/reset', body);
  }

  injectFault(body: FaultRequest): Promise<SimState> {
    return this.post('/sim/faults', body);
  }

  /** Moves the simulated clock forward by 1 to 60 minutes. */
  advance(ticks: number): Promise<SimState> {
    return this.post('/sim/advance', { ticks });
  }

  startIncident(body: StartIncidentRequest): Promise<StartIncidentResponse> {
    return this.post('/incidents', body);
  }

  incidents(): Promise<IncidentSummary[]> {
    return this.get('/incidents');
  }

  incident(id: string): Promise<IncidentRecord> {
    return this.get(`/incidents/${encodeURIComponent(id)}`);
  }

  /** The address of the event stream; see EventStreamService. */
  eventsUrl(id: string): string {
    return `${API_BASE}/incidents/${encodeURIComponent(id)}/events`;
  }

  approve(id: string, body: DecisionRequest): Promise<IncidentRecord> {
    return this.post(`/incidents/${encodeURIComponent(id)}/approve`, body);
  }

  reject(id: string, body: DecisionRequest): Promise<IncidentRecord> {
    return this.post(`/incidents/${encodeURIComponent(id)}/reject`, body);
  }

  postmortem(id: string): Promise<PostmortemResponse> {
    return this.get(`/incidents/${encodeURIComponent(id)}/postmortem`);
  }

  audit(limit = 100): Promise<AuditEntry[]> {
    return this.get(`/audit?limit=${limit}`);
  }

  private get<T>(path: string): Promise<T> {
    return this.run(this.http.get<T>(API_BASE + path));
  }

  private post<T>(path: string, body: object): Promise<T> {
    return this.run(this.http.post<T>(API_BASE + path, body));
  }

  private async run<T>(request: Observable<T>): Promise<T> {
    try {
      return await firstValueFrom(request);
    } catch (error) {
      throw toProblem(error);
    }
  }
}
