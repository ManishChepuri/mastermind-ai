import { integrationCatalog, people, seedWorkspace, teams } from './data';
import type { DemoWorkspaceClient } from './demo-workspace-client';
import { applyAction, parseAction, visibleState } from './engine';
import type { Workspace } from './types';

const databaseName = 'mastermind-visitor-demo';
const storeName = 'workspace';
const workspaceKey = 'current';
const storageError = () => new Error('This browser could not save or open demo work. Allow site storage or try another browser profile.');

type Snapshot = { state: Workspace; revision: number };

async function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(databaseName, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(storeName);
    request.onerror = () => reject(storageError());
    request.onsuccess = () => resolve(request.result);
  });
}

async function accessWorkspace(update?: (current: Snapshot) => Snapshot): Promise<Snapshot> {
  const db = await openDatabase().catch(() => { throw storageError(); });
  try {
    return await new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, update ? 'readwrite' : 'readonly');
      const store = transaction.objectStore(storeName);
      const read = store.get(workspaceKey);
      let result: Snapshot;
      let failure: unknown;
      transaction.oncomplete = () => resolve(result);
      transaction.onabort = () => reject(failure ?? storageError());
      read.onsuccess = () => {
        const current: Snapshot = read.result ?? { state: seedWorkspace(), revision: 0 };
        if (!update) {
          result = current;
          return;
        }
        // Read, apply and commit in the same transaction so concurrent tabs cannot
        // overwrite each other's work. Keep the callback synchronous for IndexedDB.
        try {
          result = update(current);
        } catch (error) {
          failure = error;
          transaction.abort();
          return;
        }
        try {
          store.put(result, workspaceKey);
        } catch {
          transaction.abort();
        }
      };
    });
  } finally {
    db.close();
  }
}

/** Runs the fictional workflow on this origin in this browser profile only. */
export const browserDemoWorkspaceClient: DemoWorkspaceClient = {
  async load(persona) {
    const person = people.find(candidate => candidate.id === persona) ?? people[0];
    const { state, revision } = await accessWorkspace();
    return {
      ...visibleState(state, person), people, teams, revision,
      integrations: integrationCatalog.filter(item => item.id !== 'azure-db'),
    };
  },
  async submit(persona, projectId, action) {
    const command = parseAction({ ...action, actionId: crypto.randomUUID(), userId: persona, projectId });
    if (!people.some(candidate => candidate.id === persona)) throw new Error('Choose a valid demo persona.');
    await accessWorkspace(({ state, revision }) => ({
      state: command.action === 'reset' ? seedWorkspace() : applyAction(state, command),
      revision: revision + 1,
    }));
  },
};
