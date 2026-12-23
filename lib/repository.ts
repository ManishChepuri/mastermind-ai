import { AsyncLocalStorage } from 'node:async_hooks';
import type { Workspace } from './types';
export interface WorkspaceRepository {
 load(id:string):Promise<{state:Workspace;revision:number}|null>;
 create(id:string):Promise<void>;
 save(id:string,state:Workspace,expectedRevision:number):Promise<boolean>;
}

// Only the Worker entry point supplies a demo repository. Native Next does not
// import the Worker or silently start a second, non-durable demo workspace.
const demoRepositories = new AsyncLocalStorage<WorkspaceRepository | undefined>();

export function runWithDemoRepository<T>(repository: WorkspaceRepository | undefined, run: () => T): T {
  return demoRepositories.run(repository, run);
}

export function getDemoRepository(): WorkspaceRepository | undefined {
  return demoRepositories.getStore();
}
