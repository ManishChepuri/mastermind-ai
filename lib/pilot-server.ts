import { createCipheriv, createDecipheriv, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';
import { NextRequest, NextResponse } from 'next/server';
import { z } from 'zod';
import { isSupabasePublicKey, trustedLiveOrigin } from './live-config';
import { pilotEntryPath, pilotIdentity, pilotRole, publicPilotEnabled } from './pilot-entry';

const cookieName = 'mastermind-pilot';
const maxBody = 360_000;
const entry = z.object({ role: pilotRole }).strict();
const credential = z.object({ id: z.string().uuid(), email: z.string().email(), password: z.string().min(16) });
const accounts = z.object({ alex: credential, jordan: credential, priya: credential }).strict();
const authResult = z.object({ access_token: z.string().min(16).max(2400), expires_in: z.number().int().positive(),
  user: z.object({ id: z.string().uuid() }) });
const cookie = z.object({ browser: z.string().uuid(), session: pilotIdentity.extend({
  token: z.string().min(16).max(2400), until: z.number().int(),
}).optional() });

type VisitorCookie = z.infer<typeof cookie>;
const privateHeaders = { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', Vary: 'Cookie' };

function config() {
  const key = process.env.MASTERMIND_PILOT_COOKIE_KEY ?? '';
  const publishable = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? '';
  if (!/^[A-Za-z0-9_-]{43}$/.test(key) || !isSupabasePublicKey(publishable)) throw new Error('Invalid pilot configuration');
  const identities = accounts.parse(JSON.parse(process.env.MASTERMIND_PILOT_ACCOUNTS ?? '{}'));
  if (new Set(Object.values(identities).map(a => a.id)).size !== 3) throw new Error('Duplicate pilot account');
  return { identities, key: Buffer.from(key, 'base64url'), publishable,
    web: trustedLiveOrigin(process.env.MASTERMIND_PILOT_WEB_ORIGIN ?? ''),
    supabase: trustedLiveOrigin(process.env.NEXT_PUBLIC_SUPABASE_URL ?? ''),
    api: trustedLiveOrigin(process.env.NEXT_PUBLIC_MASTERMIND_API_URL ?? '') };
}

type PilotConfig = ReturnType<typeof config>;

function getCookie(request: NextRequest, cfg: PilotConfig): VisitorCookie {
  const raw = request.cookies.get(cookieName)?.value ?? '';
  if (!/^[A-Za-z0-9_-]{38,3920}$/.test(raw)) return { browser: randomUUID() };
  try {
    const bytes = Buffer.from(raw, 'base64url');
    const decipher = createDecipheriv('aes-256-gcm', cfg.key, bytes.subarray(0, 12));
    decipher.setAAD(Buffer.from(cfg.web));
    decipher.setAuthTag(bytes.subarray(12, 28));
    return cookie.parse(JSON.parse(Buffer.concat([decipher.update(bytes.subarray(28)), decipher.final()]).toString('utf8')));
  } catch {
    return { browser: randomUUID() };
  }
}

function saveCookie(response: NextResponse, cfg: PilotConfig, value: VisitorCookie) {
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', cfg.key, iv);
  cipher.setAAD(Buffer.from(cfg.web));
  const data = Buffer.concat([cipher.update(JSON.stringify(value), 'utf8'), cipher.final()]);
  response.cookies.set(cookieName, Buffer.concat([iv, cipher.getAuthTag(), data]).toString('base64url'), {
    httpOnly: true, sameSite: 'strict', secure: cfg.web.startsWith('https://'), path: pilotEntryPath, maxAge: 7 * 86400,
  });
  return response;
}

function problem(status: number, code: string) {
  return NextResponse.json({ error: { code } }, { status, headers: privateHeaders });
}

function visitorResponse(session: VisitorCookie['session']) {
  return NextResponse.json({ visitor: session ? { id: session.id, role: session.role } : null }, { headers: privateHeaders });
}

async function readBody(request: NextRequest, limit: number) {
  const reader = request.body?.getReader();
  if (!reader) return '';
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let length = 0;
  let body = '';
  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) return body + decoder.decode();
      length += chunk.value.length;
      if (length > limit) return null;
      body += decoder.decode(chunk.value, { stream: true });
    }
  } finally {
    await reader.cancel();
  }
}

// Only the operations used by the signed-in workspace are available through the cookie.
const uuid = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
const readPath = new RegExp(`^/v1/(?:me/projects|(?:sources|requests)/${uuid}|requests|projects/${uuid}(?:/(?:questions|request-options|infrastructure-options|request-activity|requests|knowledge))?)$`, 'i');
const writePath = new RegExp(`^/v1/(?:ask|infrastructure|documents/ingest(?:-pdf)?|requests(?:/${uuid}(?:/retry-jira)?)?)$`, 'i');

async function openSession(request: NextRequest, cfg: PilotConfig, visitor: VisitorCookie) {
  const body = await readBody(request, 128);
  let input: z.infer<typeof entry>;
  try { input = entry.parse(JSON.parse(body ?? '')); }
  catch { return problem(400, 'invalid_pilot_role'); }
  const identity = cfg.identities[input.role];
  const options = { method: 'POST', cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(9000) } as const;
  const headers = { apikey: cfg.publishable, 'Content-Type': 'application/json' };
  const auth = await fetch(`${cfg.supabase}/auth/v1/token?grant_type=password`, { ...options, headers,
    body: JSON.stringify({ email: identity.email, password: identity.password }) });
  if (!auth.ok) return problem(auth.status === 429 ? 429 : 503, 'pilot_sign_in_unavailable');
  const issued = authResult.parse(await auth.json());
  if (issued.user.id !== identity.id) return problem(503, 'pilot_sign_in_unavailable');

  // Only an operator-registered persona can bind a session, and the binding is immutable.
  const registered = await fetch(`${cfg.supabase}/rest/v1/rpc/register_pilot_session`, { ...options,
    headers: { ...headers, Authorization: `Bearer ${issued.access_token}` },
    body: JSON.stringify({ p_persona: input.role, p_visitor: visitor.browser }) });
  if (!registered.ok || await registered.json() !== true) return problem(503, 'pilot_sign_in_unavailable');
  const session = { id: identity.id, role: input.role, token: issued.access_token,
    until: Date.now() + Math.min(45 * 60, issued.expires_in) * 1000 };
  return saveCookie(visitorResponse(session), cfg, { browser: visitor.browser, session });
}

export async function handlePilot(request: NextRequest, parts: string[]) {
  if (!publicPilotEnabled) return problem(404, 'not_found');
  try {
    const cfg = config();
    if (request.method !== 'GET' && request.headers.get('origin') !== cfg.web) return problem(403, 'invalid_origin');
    const visitor = getCookie(request, cfg);
    const active = visitor.session && visitor.session.until > Date.now() ? visitor.session : undefined;
    if (!parts.length) {
      if (request.method === 'GET') return visitorResponse(active);
      if (request.method === 'POST') return await openSession(request, cfg, visitor);
      return saveCookie(visitorResponse(undefined), cfg, { browser: visitor.browser });
    }
    const path = `/${parts.join('/')}`;
    const method = request.method;
    if (!parts.every(p => /^[a-z0-9-]+$/i.test(p)) ||
        !((method === 'GET' && readPath.test(path)) || (method === 'POST' && writePath.test(path)))) {
      return problem(404, 'not_found');
    }
    if (!active) return problem(401, 'pilot_session_expired');
    if ([...request.nextUrl.searchParams.keys()].some(p => p !== 'tab' && p !== 'before')) return problem(400, 'invalid_query');
    const requestBody = method === 'POST' ? await readBody(request, maxBody) : undefined;
    if (requestBody === null) return problem(413, 'source_too_large');
    const idempotency = request.headers.get('idempotency-key');
    const upstream = await fetch(`${cfg.api}${path}${request.nextUrl.search}`, {
      method, body: requestBody, cache: 'no-store', redirect: 'error',
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(55_000)]),
      headers: { Authorization: `Bearer ${active.token}`, ...(method === 'POST' ? { 'Content-Type': 'application/json' } : {}),
        ...(idempotency ? { 'Idempotency-Key': idempotency } : {}) },
    });
    return new NextResponse(upstream.body, { status: upstream.status,
      headers: { ...privateHeaders, 'Content-Type': 'application/json' } });
  } catch {
    return problem(503, 'pilot_unavailable');
  }
}

function sameSecret(given: string, expected: string) {
  const a = Buffer.from(given);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

// Vercel's daily cron calls this between 05:00 and 06:00 UTC with CRON_SECRET as a bearer token.
// It wakes the scale-to-zero worker for the nightly reset; the worker refuses a reset outside that hour.
export async function runNightlyMaintenance(request: NextRequest) {
  const secret = process.env.CRON_SECRET ?? '';
  const token = process.env.MASTERMIND_WORKER_WAKE_TOKEN ?? '';
  let worker: string;
  try {
    worker = trustedLiveOrigin(process.env.MASTERMIND_WORKER_URL ?? '', false);
  } catch {
    return problem(404, 'not_found');
  }
  if (!publicPilotEnabled || secret.length < 32 || token.length < 32) return problem(404, 'not_found');
  if (!sameSecret(request.headers.get('authorization') ?? '', `Bearer ${secret}`)) return problem(401, 'unauthorized');
  try {
    // The worker answers once the reset and queued work finish, within the 300-second function limit.
    const response = await fetch(`${worker}/v1/wake`, { method: 'POST', cache: 'no-store', redirect: 'error',
      signal: AbortSignal.timeout(290_000), body: JSON.stringify({ nightly: true }),
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' } });
    await response.body?.cancel();
    return response.ok ? NextResponse.json({ status: 'done' }, { headers: privateHeaders }) : problem(502, 'maintenance_incomplete');
  } catch {
    return problem(502, 'worker_unavailable');
  }
}
