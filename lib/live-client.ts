import { createClient } from '@supabase/supabase-js';
import { z } from 'zod';

const project = z.object({ id: z.string().uuid(), name: z.string(), external_reference: z.string().nullable(),
  visibility: z.enum(['private', 'shared']), can_ingest: z.boolean() });
const citation = z.object({ source_id: z.string().uuid(), title: z.string(), excerpt: z.string(), start: z.number().int().nonnegative(), end: z.number().int().positive() });
const source = z.object({ id: z.string().uuid(), project_id: z.string().uuid(), title: z.string(), content: z.string() });
const receipt = { id: z.string().uuid(), question: z.string(), created_at: z.string().datetime({ offset: true }), message: z.string() };
const answer = z.discriminatedUnion('outcome', [
  z.object({ ...receipt, outcome: z.literal('answer'), citations: z.array(citation).min(1) }),
  z.object({ ...receipt, outcome: z.literal('gap'), citations: z.array(citation).length(0) }),
  z.object({ ...receipt, outcome: z.literal('source_unavailable'), citations: z.array(citation).length(0) }),
]);

export type LiveProject = z.infer<typeof project>;
export type LiveCitation = z.infer<typeof citation>;
export type LiveSource = z.infer<typeof source>;
export type LiveAnswer = z.infer<typeof answer>;

function trustedOrigin(value: string) {
  const url = new URL(value);
  const loopback = url.protocol === 'http:' && (url.hostname === '127.0.0.1' || url.hostname === '[::1]');
  if (!(url.protocol === 'https:' || loopback) || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('Invalid service origin');
  }
  return url.origin;
}

function isPublicKey(key: string) {
  if (key.startsWith('sb_publishable_')) return true;
  const segments = key.split('.');
  if (segments.length !== 3) return false;
  try {
    return JSON.parse(atob(segments[1].replaceAll('-', '+').replaceAll('_', '/'))).role === 'anon';
  } catch {
    return false;
  }
}

export class LiveRequestError extends Error {
  constructor(readonly status: number, readonly code?: string) {
    super('Live workspace request failed');
  }
}

export function describeLiveError(error: unknown) {
  if (error instanceof LiveRequestError) {
    if (error.status === 401) return 'Your session has ended. Sign out and sign in again.';
    if (error.status === 403 || error.status === 404) return 'This content is no longer available to your account.';
    if (error.code === 'question_in_progress') return 'This question is still being answered. Try again in a moment.';
    if (error.code === 'idempotency_conflict') return 'This submission already belongs to a different question. Edit the question to send it again.';
    if (error.code === 'document_exists') return 'This project already has a text source.';
    if (error.status === 422) return 'Check the information you entered and try again.';
    if (error.status === 429) return 'Too many requests. Wait a moment and try again.';
  }
  return 'The workspace could not complete the request. Try again.';
}

export function createLiveClient() {
  const supabaseOrigin = trustedOrigin(process.env.NEXT_PUBLIC_SUPABASE_URL ?? '');
  const apiOrigin = trustedOrigin(process.env.NEXT_PUBLIC_MASTERMIND_API_URL ?? '');
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? '';
  if (!isPublicKey(key)) throw new Error('Invalid public sign-in key');
  const auth = createClient(supabaseOrigin, key, {
    auth: { detectSessionInUrl: false, storageKey: `mastermind-live:${supabaseOrigin}` },
    global: { fetch: (input, init) => fetch(input, { ...init, redirect: 'error', cache: 'no-store' }) },
  }).auth;

  async function request(path: string, token: string, signal: AbortSignal, body?: object, key?: string) {
    const response = await fetch(`${apiOrigin}${path}`, {
      method: body ? 'POST' : 'GET', credentials: 'omit', redirect: 'error', cache: 'no-store', signal,
      headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}),
        ...(key ? { 'Idempotency-Key': key } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) {
      const problem = z.object({ error: z.object({ code: z.string() }) }).safeParse(await response.json().catch(() => null));
      throw new LiveRequestError(response.status, problem.success ? problem.data.error.code : undefined);
    }
    return response.json();
  }

  return {
    auth,
    async listProjects(token: string, signal: AbortSignal) {
      return z.object({ projects: z.array(project) }).parse(await request('/v1/me/projects', token, signal)).projects;
    },
    async ask(projectId: string, question: string, key: string, token: string, signal: AbortSignal) {
      return answer.parse(await request('/v1/ask', token, signal, { project_id: projectId, question }, key));
    },
    async questions(projectId: string, token: string, signal: AbortSignal) {
      return z.object({ questions: z.array(answer) }).parse(
        await request(`/v1/projects/${encodeURIComponent(projectId)}/questions`, token, signal)).questions;
    },
    async source(sourceId: string, token: string, signal: AbortSignal) {
      return source.parse(await request(`/v1/documents/${encodeURIComponent(sourceId)}`, token, signal));
    },
    async ingest(projectId: string, title: string, content: string, token: string, signal: AbortSignal) {
      return source.omit({ content: true }).parse(await request('/v1/documents/ingest', token, signal,
        { project_id: projectId, title, content }));
    },
  };
}

export type LiveClient = ReturnType<typeof createLiveClient>;

export function openCitedPassage(citation: LiveCitation, document: LiveSource, projectId: string) {
  const text = Array.from(document.content);
  if (document.id !== citation.source_id || document.project_id !== projectId || document.title !== citation.title
      || citation.end > text.length || citation.end <= citation.start
      || text.slice(citation.start, citation.end).join('') !== citation.excerpt) {
    throw new Error('The source no longer matches this citation');
  }
  return { before: text.slice(0, citation.start).join(''), excerpt: citation.excerpt, after: text.slice(citation.end).join('') };
}
