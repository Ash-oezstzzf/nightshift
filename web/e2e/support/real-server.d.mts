import type { Role } from '../../src/app/core/api-types';

export interface RealServer {
  url: string;
  /** Adds a person as an administrator does. The password is temporary. */
  addUser(name: string, role: Role, password: string): void;
  stop(): Promise<void>;
}

export function startReal(): Promise<RealServer>;
