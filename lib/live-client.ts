import { createClient } from '@supabase/supabase-js';
import { z } from 'zod';
import { isSupabasePublicKey, trustedLiveOrigin } from './live-config';
import { pilotEntryPath, pilotSession, pilotSessionMarker, type PilotRole } from './pilot-entry';

const project = z.object({ id: z.string().uuid(), name: z.string(), external_reference: z.string().nullable(),
  visibility: z.enum(['private', 'shared']), can_ingest: z.boolean() });
const sourceKind = z.enum(['policy', 'document', 'approved_answer']);
const indexStatus = z.enum(['pending', 'ready', 'failed']);
const citation = z.object({ source_id: z.string().uuid(), title: z.string(), excerpt: z.string(),
  start: z.number().int().nonnegative(), end: z.number().int().positive(), kind: sourceKind,
  owner: z.string().nullable(), version: z.number().int().positive().nullable(), published_at: z.string().datetime({ offset: true }).nullable(),
  page: z.number().int().positive().nullable() });
const source = z.object({ id: z.string().uuid(), project_id: z.string().uuid(), title: z.string(), content: z.string() });
const knowledgeSource = source.omit({ content: true }).extend({ kind: sourceKind, owner: z.string(),
  version: z.number().int().positive().nullable(), published_at: z.string().datetime({ offset: true }), index_status: indexStatus.nullable(),
  revision: z.string() });
const receipt = { id: z.string().uuid(), question: z.string(), created_at: z.string().datetime({ offset: true }),
  message: z.string(), route_id: z.string().uuid().nullable() };
const answer = z.discriminatedUnion('outcome', [
  z.object({ ...receipt, outcome: z.literal('answer'), citations: z.array(citation).min(1) }),
  z.object({ ...receipt, outcome: z.literal('gap'), citations: z.array(citation).length(0) }),
  z.object({ ...receipt, outcome: z.enum(['source_unavailable', 'clarify', 'conflict', 'access', 'outside_scope', 'routed']),
    citations: z.array(citation).length(0) }),
]);

const id = z.string().uuid();
const timestamp = z.string().datetime({ offset: true });
const route = z.object({ id, sending_team: z.string(), receiving_team: z.string(), shared_context: z.string() });
const requestOptions = z.object({ routes: z.array(route), links: z.array(z.object({ question_id: id, request_id: id })) });
export const infrastructureChoices = {
  environment: ['development', 'test', 'staging', 'production'],
  os: ['Ubuntu Linux', 'Windows Server'],
  network: ['Development isolated', 'Production private', 'Restricted - needs review'],
  classification: ['public', 'internal', 'confidential', 'restricted'],
} as const;
export const infrastructureLimits = { cpu: 128, memory: 1024, storage: 100000 } as const;
const infrastructure = z.object({ purpose: z.string().trim().min(1).max(2000), environment: z.enum(infrastructureChoices.environment),
  os: z.enum(infrastructureChoices.os), cpu: z.number().int().min(1).max(infrastructureLimits.cpu),
  memory: z.number().int().min(1).max(infrastructureLimits.memory), storage: z.number().int().min(1).max(infrastructureLimits.storage),
  network: z.enum(infrastructureChoices.network), classification: z.enum(infrastructureChoices.classification) });
const requestKind = z.enum(['question', 'infrastructure']);
const jiraMode = z.enum(['sandbox', 'synthetic']);
const jiraUrl = z.string().regex(/^https:\/\/[a-z0-9-]+\.atlassian\.net\/browse\/[A-Z][A-Z0-9]{1,19}-[1-9][0-9]{0,19}$/);
const requestSummary = z.object({ id, question: z.string(), shared_context: z.string(), sending_team: z.string(),
  receiving_team: z.string(), created_at: timestamp, reviewed_at: timestamp.nullable(), kind: requestKind,
  status: z.enum(['open', 'in_review', 'answered']), incoming: z.boolean(), outgoing: z.boolean(),
  jira_status: z.enum(['not_connected', 'queued', 'reconciling', 'delivered', 'failed', 'needs_attention']),
  jira_mode: jiraMode.nullable(), jira_key: z.string().nullable(), jira_url: jiraUrl.nullable(), jira_checked_at: timestamp.nullable(),
  jira_issue_status: z.enum(['open', 'in_progress', 'done', 'unknown']).nullable(), can_retry_jira: z.boolean(),
  jira_problem: z.enum(['destination_changed', 'mapping_unverified', 'provider_rejected', 'rate_limited', 'provider_unavailable',
    'create_uncertain', 'issue_not_found', 'multiple_matches']).nullable(),
});
const replyVersion = z.object({ version: z.number().int().positive(), body: z.string(), created_at: timestamp,
  approval_status: z.enum(['unapproved', 'approved', 'superseded', 'withdrawn']),
  index_status: z.union([indexStatus, z.literal('unavailable')]).nullable(),
  approval: z.object({ approved_at: timestamp, withdrawn_at: timestamp.nullable(), sending_team: z.string(),
    receiving_team: z.string(), scope: z.literal('original_project') }).nullable() });
const requestDetail = requestSummary.extend({ infrastructure: infrastructure.nullable(), can_approve: z.boolean(), replies: z.array(replyVersion) });
const requestPage = z.object({ requests: z.array(requestSummary), next_before: id.nullable() });
const projectActivity = z.object({
  activity: z.array(z.object({ id: z.string(), request_id: id, occurred_at: timestamp, jira_mode: jiraMode.nullable(),
    kind: z.enum(['infrastructure_submitted', 'question_handed_off', 'review_started', 'reply_sent', 'reply_revised', 'reply_approved',
      'approval_withdrawn', 'jira_queued', 'jira_delivered', 'jira_status_updated', 'jira_failed', 'jira_reconciling', 'jira_needs_attention', 'jira_retry_requested']) })),
  connections: z.array(z.object({ id, kind: requestKind, team: z.string(), mode: jiraMode, checked_at: timestamp.nullable(),
    status: z.enum(['unverified', 'verified', 'degraded']) })),
});

export type LiveRoute = z.infer<typeof route>;
export type LiveInfrastructure = z.infer<typeof infrastructure>;
export type LiveProjectActivity = z.infer<typeof projectActivity>;
export const parseInfrastructure = (input: unknown) => infrastructure.safeParse(input);
export type LiveRequestOptions = z.infer<typeof requestOptions>;
export type LiveRequestSummary = z.infer<typeof requestSummary>;
export type LiveTeamRequest = z.infer<typeof requestDetail>;
export type LiveReplyVersion = z.infer<typeof replyVersion>;
export type LiveRequestPage = z.infer<typeof requestPage>;
export type LiveRequestTab = 'incoming' | 'waiting' | 'answered';
export type LiveRequestAction = { action: 'review' } | { action: 'reply'; body: string } |
  { action: 'revise'; version: number; body: string } | { action: 'approve' | 'withdraw'; version: number };

export type LiveProject = z.infer<typeof project>;
export type LiveCitation = z.infer<typeof citation>;
export type LiveSource = z.infer<typeof source>;
export type LiveKnowledgeSource = z.infer<typeof knowledgeSource>;
export type LiveAnswer = z.infer<typeof answer>;

export class LiveRequestError extends Error {
  constructor(readonly status: number, readonly code?: string) {
    super('Live workspace request failed');
  }
}

export function describeLiveError(error: unknown) {
  if (error instanceof LiveRequestError) {
    if (error.status === 401) return 'Your session has ended. Sign out and sign in again.';
    if (error.code === 'forbidden') return 'Your team role does not allow this action.';
    if (error.status === 403 || error.status === 404) return 'This content is no longer available to your account.';
    if (error.code === 'question_in_progress') return 'This question is still being answered. Try again in a moment.';
    if (error.code === 'idempotency_conflict') return 'This submission already belongs to a different question. Edit the question to send it again.';
    if (error.code === 'document_exists') return 'This source is already in the project.';
    if (error.code === 'index_not_ready') return 'Search is updating. Try again when indexing is complete.';
    if (error.code === 'pdf_encrypted') return 'Choose a PDF without password protection.';
    if (error.code === 'pdf_scanned') return 'This PDF has no readable text. Export it as a text-based PDF and try again.';
    if (error.code === 'pdf_too_large' || error.code === 'source_too_large') return 'Choose a PDF under 256 KiB with up to 12 pages and 8,000 extracted characters.';
    if (error.code === 'invalid_pdf' || error.code === 'pdf_invalid') return 'Choose a readable, text-based PDF.';
    if (error.code === 'sensitive_text') return 'Remove possible credentials or sensitive numbers before sharing.';
    if (error.code === 'pilot_daily_limit') return 'The pilot has reached a daily limit for this action. Try again tomorrow (UTC).';
    if (error.code === 'pilot_reset') return 'The pilot is resetting its fictional data. Try again shortly.';
    if (error.code === 'jira_not_mapped') return 'This request has no Jira destination.';
    if (error.code === 'jira_destination_changed') return 'The saved Jira destination is no longer eligible. Ask a workspace operator to check the mapping.';
    if (error.code === 'handoff_conflict') return 'This question already has a handoff. Refresh your history to open it.';
    if (error.code === 'reply_conflict') return 'This request changed. Check the latest reply before trying again.';
    if (error.code === 'unchanged') return 'Edit the reply before saving a new version.';
    if (error.code === 'approval_missing' || error.code === 'approval_withdrawn') return 'This approval is no longer available.';
    if (error.status === 422) return 'Check the information you entered and try again.';
    if (error.status === 429) return 'Too many requests. Wait a moment and try again.';
  }
  return 'The workspace could not complete the request. Try again.';
}

export type LiveProjectsState = { projects: LiveProject[]; error: string };

export function settleProjects(previous: LiveProjectsState | null, result: { projects: LiveProject[] } | { error: unknown }): LiveProjectsState {
  if ('projects' in result) return { projects: result.projects, error: '' };
  const accessLost = result.error instanceof LiveRequestError && [401, 403, 404].includes(result.error.status);
  return { projects: accessLost ? [] : previous?.projects ?? [], error: describeLiveError(result.error) };
}

export function createLiveClient() {
  const supabaseOrigin = trustedLiveOrigin(process.env.NEXT_PUBLIC_SUPABASE_URL ?? '');
  const apiOrigin = trustedLiveOrigin(process.env.NEXT_PUBLIC_MASTERMIND_API_URL ?? '');
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? '';
  if (!isSupabasePublicKey(key)) throw new Error('Invalid public sign-in key');
  const auth = createClient(supabaseOrigin, key, {
    auth: { detectSessionInUrl: false, storageKey: `mastermind-live:${supabaseOrigin}` },
    global: { fetch: (input, init) => fetch(input, { ...init, redirect: 'error', cache: 'no-store' }) },
  }).auth;

  async function result(response: Response) {
    if (!response.ok) {
      const problem = z.object({ error: z.object({ code: z.string() }) }).safeParse(await response.json().catch(() => null));
      throw new LiveRequestError(response.status, problem.success ? problem.data.error.code : undefined);
    }
    return response.json();
  }

  function request(path: string, token: string, signal: AbortSignal, body?: object, key?: string) {
    const visitor = token === pilotSessionMarker;
    return fetch(`${visitor ? pilotEntryPath : apiOrigin}${path}`, {
      method: body ? 'POST' : 'GET', credentials: visitor ? 'same-origin' : 'omit', redirect: 'error', cache: 'no-store', signal,
      headers: { ...(visitor ? {} : { Authorization: `Bearer ${token}` }), ...(body ? { 'Content-Type': 'application/json' } : {}),
        ...(key ? { 'Idempotency-Key': key } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    }).then(result);
  }

  async function visitor(method: 'GET' | 'POST' | 'DELETE', role?: PilotRole, signal?: AbortSignal) {
    const response = await fetch(pilotEntryPath, { method, credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal,
      ...(role ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role }) } : {}) });
    return pilotSession.parse(await result(response)).visitor;
  }

  return {
    auth,
    // Unauthenticated and side-effect free; the first call after a quiet period wakes the scale-to-zero API.
    async health(signal: AbortSignal) {
      const response = await fetch(`${apiOrigin}/v1/health`, { credentials: 'omit', redirect: 'error', cache: 'no-store', signal });
      if (!response.ok) throw new LiveRequestError(response.status);
    },
    readVisitor: (signal: AbortSignal) => visitor('GET', undefined, signal),
    tryAs: (role: PilotRole) => visitor('POST', role),
    signOutVisitor: () => visitor('DELETE'),
    async listProjects(token: string, signal: AbortSignal) {
      return z.object({ projects: z.array(project) }).parse(await request('/v1/me/projects', token, signal)).projects;
    },
    async ask(projectId: string, question: string, allowHandoff: boolean, key: string, token: string, signal: AbortSignal) {
      return answer.parse(await request('/v1/ask', token, signal,
        { project_id: projectId, question, allow_handoff: allowHandoff }, key));
    },
    async questions(projectId: string, token: string, signal: AbortSignal) {
      return z.object({ questions: z.array(answer) }).parse(
        await request(`/v1/projects/${encodeURIComponent(projectId)}/questions`, token, signal)).questions;
    },
    async requestOptions(projectId: string, token: string, signal: AbortSignal) {
      return requestOptions.parse(await request(`/v1/projects/${encodeURIComponent(projectId)}/request-options`, token, signal));
    },
    async infrastructureOptions(projectId: string, token: string, signal: AbortSignal) {
      return z.array(route).parse(await request(`/v1/projects/${encodeURIComponent(projectId)}/infrastructure-options`, token, signal));
    },
    async submitInfrastructure(projectId: string, routeId: string, payload: LiveInfrastructure, key: string, token: string, signal: AbortSignal) {
      return requestDetail.parse(await request('/v1/infrastructure', token, signal, { ...payload, project_id: projectId, route_id: routeId }, key));
    },
    async projectActivity(projectId: string, token: string, signal: AbortSignal) {
      return projectActivity.parse(await request(`/v1/projects/${encodeURIComponent(projectId)}/request-activity`, token, signal));
    },
    async retryJira(requestId: string, token: string, signal: AbortSignal) {
      return requestDetail.parse(await request(`/v1/requests/${encodeURIComponent(requestId)}/retry-jira`, token, signal, {}));
    },
    async teamRequests(scope: { projectId: string } | { tab: LiveRequestTab }, before: string | null, token: string, signal: AbortSignal) {
      const params = new URLSearchParams('tab' in scope ? { tab: scope.tab } : {});
      if (before) params.set('before', before);
      const path = 'projectId' in scope ? `/v1/projects/${encodeURIComponent(scope.projectId)}/requests` : '/v1/requests';
      return requestPage.parse(await request(`${path}?${params}`, token, signal));
    },
    async teamRequest(requestId: string, token: string, signal: AbortSignal) {
      return requestDetail.parse(await request(`/v1/requests/${encodeURIComponent(requestId)}`, token, signal));
    },
    async sendHandoff(questionId: string, routeId: string, sharedQuestion: string, token: string, signal: AbortSignal) {
      return requestDetail.parse(await request('/v1/requests', token, signal,
        { question_id: questionId, route_id: routeId, shared_question: sharedQuestion }));
    },
    async updateTeamRequest(requestId: string, action: LiveRequestAction, token: string, signal: AbortSignal) {
      return requestDetail.parse(await request(`/v1/requests/${encodeURIComponent(requestId)}`, token, signal, action));
    },
    async source(sourceId: string, token: string, signal: AbortSignal) {
      return source.parse(await request(`/v1/sources/${encodeURIComponent(sourceId)}`, token, signal));
    },
    async knowledge(projectId: string, token: string, signal: AbortSignal) {
      return z.array(knowledgeSource).parse(await request(`/v1/projects/${encodeURIComponent(projectId)}/knowledge`, token, signal));
    },
    async ingest(projectId: string, title: string, content: string, sourceFormat: 'text' | 'markdown', isPolicy: boolean,
      token: string, signal: AbortSignal) {
      return source.omit({ content: true }).parse(await request('/v1/documents/ingest', token, signal,
        { project_id: projectId, title, content, source_format: sourceFormat, is_policy: isPolicy }));
    },
    async ingestPdf(projectId: string, title: string, bytes: Uint8Array, isPolicy: boolean, token: string, signal: AbortSignal) {
      let binary = '';
      for (const byte of bytes) binary += String.fromCharCode(byte);
      return source.omit({ content: true }).parse(await request('/v1/documents/ingest-pdf', token, signal,
        { project_id: projectId, title, pdf: btoa(binary), is_policy: isPolicy }));
    },
  };
}

export type LiveClient = ReturnType<typeof createLiveClient>;

export function jiraIssueUrl(request: Pick<LiveRequestSummary, 'jira_mode' | 'jira_status' | 'jira_key' | 'jira_url'>) {
  if (request.jira_mode !== 'sandbox' || request.jira_status !== 'delivered' || !request.jira_url || !request.jira_key) return null;
  try {
    const url = new URL(request.jira_url);
    return url.protocol === 'https:' && url.hostname.endsWith('.atlassian.net') && !url.port && !url.username && !url.password &&
      !url.search && !url.hash && url.pathname === `/browse/${encodeURIComponent(request.jira_key)}` ? url.href : null;
  } catch {
    return null;
  }
}

export function openCitedPassage(citation: LiveCitation, document: LiveSource, projectId: string) {
  const text = Array.from(document.content);
  if (document.id !== citation.source_id || document.project_id !== projectId || document.title !== citation.title
      || citation.end > text.length || citation.end <= citation.start
      || text.slice(citation.start, citation.end).join('') !== citation.excerpt) {
    throw new Error('The source no longer matches this citation');
  }
  return { before: text.slice(0, citation.start).join(''), excerpt: citation.excerpt, after: text.slice(citation.end).join('') };
}
