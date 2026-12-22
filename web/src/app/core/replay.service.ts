import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { DOCUMENT, Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { ApiProblem } from './api-problem';
import type { ReplayFile, ReplayIndexEntry } from './api-types';
import { isIncidentEvent } from './event-parse';

export const REPLAY_FORMAT = 'nightshift-replay/1';
const REPLAY_ID = /^[a-z0-9-]{1,64}$/;

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function isReplayFile(value: unknown, id: string): value is ReplayFile {
  return (
    isObject(value) &&
    value['format'] === REPLAY_FORMAT &&
    value['id'] === id &&
    typeof value['title'] === 'string' &&
    typeof value['model'] === 'string' &&
    typeof value['recorded_at'] === 'string' &&
    isObject(value['state_before']) &&
    isObject(value['evidence']) &&
    Array.isArray(value['events']) &&
    value['events'].length > 0 &&
    value['events'].every(isIncidentEvent)
  );
}

function isIndexEntry(value: unknown): value is ReplayIndexEntry {
  return (
    isObject(value) &&
    typeof value['id'] === 'string' &&
    REPLAY_ID.test(value['id']) &&
    typeof value['title'] === 'string' &&
    typeof value['outcome'] === 'string'
  );
}

/** Loads recorded runs: static files next to the app, found relative to the base href. */
@Injectable({ providedIn: 'root' })
export class ReplayService {
  private readonly http = inject(HttpClient);
  private readonly document = inject(DOCUMENT);

  async index(): Promise<ReplayIndexEntry[]> {
    const body = await this.fetch('index');
    if (!Array.isArray(body)) throw badRecording();
    return body.filter(isIndexEntry);
  }

  async load(id: string): Promise<ReplayFile> {
    if (!REPLAY_ID.test(id)) throw notFound();
    const body = await this.fetch(id);
    if (!isReplayFile(body, id)) throw badRecording();
    return body;
  }

  private async fetch(name: string): Promise<unknown> {
    const url = new URL(`replays/${name}.json`, this.document.baseURI).href;
    try {
      return await firstValueFrom(this.http.get<unknown>(url));
    } catch (error) {
      if (!(error instanceof HttpErrorResponse) || error.status === 0) {
        throw new ApiProblem({
          status: 0,
          code: 'offline',
          message: "The recorded runs can't be loaded.",
        });
      }
      throw error.status === 404 ? notFound() : badRecording();
    }
  }
}

function notFound(): ApiProblem {
  return new ApiProblem({
    status: 404,
    code: 'not_found',
    message: "There's no recorded run at this address.",
  });
}

function badRecording(): ApiProblem {
  return new ApiProblem({
    status: 0,
    code: 'bad_recording',
    message: "This recorded run can't be read.",
  });
}
