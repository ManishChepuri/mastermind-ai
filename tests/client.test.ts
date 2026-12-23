import assert from 'node:assert/strict';
import test from 'node:test';
import { createDemoWorkspaceClient } from '../lib/demo-workspace-client';
import { validateNativePilotEnvironment } from '../lib/live-config';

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

test('native pilot validates its public config before bundling', () => {
  const hosted = { VERCEL: '1', NEXT_PUBLIC_MASTERMIND_MODE: 'live',
    NEXT_PUBLIC_SUPABASE_URL: 'https://sandbox.example', NEXT_PUBLIC_MASTERMIND_API_URL: 'https://api.example',
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: 'sb_publishable_fixture' };
  assert.doesNotThrow(() => validateNativePilotEnvironment({}));
  assert.doesNotThrow(() => validateNativePilotEnvironment(hosted));
  assert.throws(() => validateNativePilotEnvironment({ VERCEL: '1' }), /MODE=live/);
  assert.throws(() => validateNativePilotEnvironment({ ...hosted, NEXT_PUBLIC_MASTERMIND_API_URL: 'https://api.example/v1' }), /API_URL/);
  assert.throws(() => validateNativePilotEnvironment({ ...hosted, NEXT_PUBLIC_SUPABASE_URL: 'http://127.0.0.1:54321' }), /SUPABASE_URL/);
  const legacy = (role: string) => `header.${Buffer.from(JSON.stringify({ role })).toString('base64url')}.signature`;
  for (const key of ['sb_secret_fixture', legacy('service_role')]) {
    assert.throws(() => validateNativePilotEnvironment({ ...hosted, NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: key }),
      { message: 'NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY must be a publishable or legacy anon key.' });
  }
  assert.doesNotThrow(() => validateNativePilotEnvironment({ ...hosted, VERCEL: undefined,
    NEXT_PUBLIC_SUPABASE_URL: 'http://127.0.0.1:54321', NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: legacy('anon') }));
});
