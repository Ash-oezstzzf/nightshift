export interface TestServer {
  url: string;
  stop(): void;
}

export function startMock(): Promise<TestServer>;
export function startPages(): Promise<TestServer>;
