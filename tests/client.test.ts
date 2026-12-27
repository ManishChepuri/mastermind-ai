import assert from 'node:assert/strict';
import test from 'node:test';
import { createDemoWorkspaceClient } from '../lib/demo-workspace-client';
import { validateNativeEnvironment } from '../lib/live-config';
import { LiveRequestError, settleProjects, type LiveProject } from '../lib/live-client';
import { waitForLiveApi } from '../lib/pilot-wake';

test('demo client sends persona reads and complete commands through the workspace API', async () => {
  const calls: { url: string; init?: RequestInit }[] = [];
  const client = createDemoWorkspaceClient(async (input, init) => {
    calls.push({ url: String(input), init });
    return Response.json(calls.length === 1 ? { revision: 7 } : { ok: true });
  });
  assert.deepEqual(await client.load('alex & priya'), { revision: 7 });
  await client.submit('alex', 'fraud-scoring', { action: 'ask', question: 'Why?' });
  assert.equal(calls[0].url, '/api/workspace?user=alex%20%26%20priya');
  assert.equal(calls[1].url, '/api/workspace');
  assert.equal(calls[1].init?.method, 'POST');
  assert.deepEqual(calls[1].init?.headers, { 'Content-Type': 'application/json' });
  const body = JSON.parse(String(calls[1].init?.body));
  assert.match(body.actionId, /^[0-9a-f-]{36}$/);
  assert.deepEqual({ ...body, actionId: 'id' }, { userId: 'alex', projectId: 'fraud-scoring', actionId: 'id', action: 'ask', question: 'Why?' });
});

test('demo client preserves server errors, fallback messages, and network failures', async () => {
  const client = createDemoWorkspaceClient(async () => Response.json({ error: 'Please retry.' }, { status: 503 }));
  await assert.rejects(client.load('alex'), { message: 'Please retry.' });
  await assert.rejects(client.submit('alex', 'fraud-scoring', { action: 'reset' }), { message: 'Please retry.' });
  const fallback = createDemoWorkspaceClient(async () => Response.json({}, { status: 500 }));
  await assert.rejects(fallback.load('alex'), { message: 'Workspace unavailable.' });
  await assert.rejects(fallback.submit('alex', 'fraud-scoring', { action: 'reset' }), { message: 'Workspace update failed.' });
  const offline = createDemoWorkspaceClient(async () => { throw new TypeError('offline'); });
  await assert.rejects(offline.load('alex'), TypeError);
  await assert.rejects(offline.submit('alex', 'fraud-scoring', { action: 'reset' }), TypeError);
});

test('native builds require an explicit choice on Vercel and the public demo needs no service config', () => {
  const demo = { NEXT_PUBLIC_MASTERMIND_MODE: 'demo' };
  assert.doesNotThrow(() => validateNativeEnvironment({}));
  assert.doesNotThrow(() => validateNativeEnvironment(demo));
  assert.doesNotThrow(() => validateNativeEnvironment({ ...demo, VERCEL: '1' }));
  for (const mode of [undefined, '', 'preview', 'LIVE', 'live ']) {
    assert.throws(() => validateNativeEnvironment({ VERCEL: '1', NEXT_PUBLIC_MASTERMIND_MODE: mode }),
      /NEXT_PUBLIC_MASTERMIND_MODE/);
  }
  assert.throws(() => validateNativeEnvironment({ NEXT_PUBLIC_MASTERMIND_MODE: 'lve' }), /NEXT_PUBLIC_MASTERMIND_MODE/);
});

test('native live builds validate their public config before bundling', () => {
  const hosted = { VERCEL: '1', NEXT_PUBLIC_MASTERMIND_MODE: 'live',
    NEXT_PUBLIC_SUPABASE_URL: 'https://sandbox.example', NEXT_PUBLIC_MASTERMIND_API_URL: 'https://api.example',
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: 'sb_publishable_fixture' };
  assert.doesNotThrow(() => validateNativeEnvironment(hosted));
  for (const name of ['NEXT_PUBLIC_SUPABASE_URL', 'NEXT_PUBLIC_MASTERMIND_API_URL', 'NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY']) {
    for (const vercel of ['1', undefined]) {
      assert.throws(() => validateNativeEnvironment({ ...hosted, VERCEL: vercel, [name]: undefined }), new RegExp(name));
    }
  }
  assert.throws(() => validateNativeEnvironment({ ...hosted, NEXT_PUBLIC_MASTERMIND_API_URL: 'https://api.example/v1' }), /API_URL/);
  assert.throws(() => validateNativeEnvironment({ ...hosted, NEXT_PUBLIC_SUPABASE_URL: 'http://127.0.0.1:54321' }), /SUPABASE_URL/);
  const legacy = (role: string) => `header.${Buffer.from(JSON.stringify({ role })).toString('base64url')}.signature`;
  for (const key of ['sb_secret_fixture', legacy('service_role')]) {
    assert.throws(() => validateNativeEnvironment({ ...hosted, NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: key }),
      { message: 'NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY must be a publishable or legacy anon key.' });
  }
  assert.doesNotThrow(() => validateNativeEnvironment({ ...hosted, VERCEL: undefined,
    NEXT_PUBLIC_SUPABASE_URL: 'http://127.0.0.1:54321', NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: legacy('anon') }));
});

test('project refresh keeps the last list on transient failures and clears it on access loss', () => {
  const project: LiveProject = { id: '00000000-0000-4000-8000-000000000001', name: 'Fraud scoring',
    external_reference: null, visibility: 'shared', can_ingest: false };
  const loaded = settleProjects(null, { projects: [project] });
  assert.deepEqual(loaded, { projects: [project], error: '' });
  const offline = settleProjects(loaded, { error: new TypeError('Failed to fetch') });
  assert.deepEqual(offline.projects, [project]);
  assert.notEqual(offline.error, '');
  assert.deepEqual(settleProjects(offline, { error: new LiveRequestError(503) }).projects, [project]);
  assert.deepEqual(settleProjects(offline, { projects: [project] }), loaded);
  assert.deepEqual(settleProjects(offline, { projects: [] }), { projects: [], error: '' });
  for (const status of [401, 403, 404]) {
    const lost = settleProjects(loaded, { error: new LiveRequestError(status) });
    assert.deepEqual(lost.projects, []);
    assert.notEqual(lost.error, '');
  }
  const firstLoad = settleProjects(null, { error: new TypeError('Failed to fetch') });
  assert.deepEqual(firstLoad.projects, []);
  assert.notEqual(firstLoad.error, '');
});

test('the wake-up wait retries a starting API until it answers and gives up after its limit', async () => {
  let clock = 0;
  const now = () => clock;
  const wait = async (ms: number) => { clock += ms; };
  const attempts: number[] = [];
  const startsOnThird = async () => {
    attempts.push(clock);
    clock += 1000;
    if (attempts.length < 3) throw new LiveRequestError(503);
  };
  assert.equal(await waitForLiveApi(startsOnThird, new AbortController().signal, { now, wait, limitMs: 60_000 }), true);
  assert.deepEqual(attempts, [0, 3000, 6000]);

  clock = 0;
  let calls = 0;
  const never = async () => { calls++; clock += 1000; throw new TypeError('connection reset'); };
  assert.equal(await waitForLiveApi(never, new AbortController().signal, { now, wait, limitMs: 10_000 }), false);
  assert.equal(calls, 4);

  const stopped = new AbortController();
  stopped.abort();
  assert.equal(await waitForLiveApi(async () => undefined, stopped.signal, { now, wait }), false);
});
