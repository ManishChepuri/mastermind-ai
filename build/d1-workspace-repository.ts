import { seedWorkspace } from '../lib/data';
import type { WorkspaceRepository } from '../lib/repository';
import type { Workspace } from '../lib/types';

export class D1WorkspaceRepository implements WorkspaceRepository {
  constructor(private readonly db: D1Database) {}

  async load(id: string) {
    const row = await this.db.prepare('SELECT payload, revision FROM workspaces WHERE id = ?')
      .bind(id).first<{ payload: string; revision: number }>();
    return row ? { state: JSON.parse(row.payload) as Workspace, revision: row.revision } : null;
  }

  async create(id: string) {
    await this.db.prepare('INSERT OR IGNORE INTO workspaces (id, payload, revision, created_at) VALUES (?, ?, 0, ?)')
      .bind(id, JSON.stringify(seedWorkspace()), new Date().toISOString()).run();
  }

  async save(id: string, state: Workspace, revision: number) {
    const result = await this.db.prepare('UPDATE workspaces SET payload = ?, revision = revision + 1 WHERE id = ? AND revision = ?')
      .bind(JSON.stringify(state), id, revision).run();
    return result.meta.changes === 1;
  }
}
