import type { Action, ViewState } from './types';

/** The legacy demo uses fictional personas, not authenticated identities. */
export interface DemoWorkspaceClient {
  load(persona: string): Promise<ViewState>;
  submit(persona: string, projectId: string, action: Partial<Action>): Promise<void>;
}

/** The only browser adapter for the cookie-scoped demo workspace API. */
export function createDemoWorkspaceClient(request: typeof fetch = fetch): DemoWorkspaceClient {
  return {
    async load(persona) {
      const response = await request(`/api/workspace?user=${encodeURIComponent(persona)}`);
      const payload = await response.json() as ViewState & { error?: string };
      if (!response.ok) throw new Error(payload.error ?? 'Workspace unavailable.');
      return payload;
    },
    async submit(persona, projectId, action) {
      const response = await request('/api/workspace', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ userId: persona, projectId, actionId: crypto.randomUUID(), ...action }),
      });
      const result = await response.json() as { error?: string };
      if (!response.ok) throw new Error(result.error ?? 'Workspace update failed.');
    },
  };
}

export const demoWorkspaceClient: DemoWorkspaceClient = createDemoWorkspaceClient();
