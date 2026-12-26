import assert from 'node:assert/strict';
import { test } from 'node:test';
import { NextRequest } from 'next/server';

const web = 'https://work.example.test';
const supabase = 'https://db.example.test';
const api = 'https://api.example.test';
const ids = { alex: '1da1fa59-3f4b-4ba5-bab9-923f657fa3a1', jordan: 'fc24a7dd-2e55-4d8f-80b8-8f846bcbcaf1',
  priya: 'db913b63-a740-4079-ada3-78329e020db6' };
const password = 'fictional-fixture-password';
const signedToken = 'server-fixture-user-token';

function request(method: string, path: string, opts: { origin?: string; cookie?: string; body?: string; idempotency?: string } = {}) {
  return new NextRequest(`${web}/api/pilot${path}`, { method, body: opts.body, headers: {
    ...(opts.origin ? { Origin: opts.origin } : {}), ...(opts.cookie ? { Cookie: opts.cookie } : {}),
    ...(opts.idempotency ? { 'Idempotency-Key': opts.idempotency } : {}),
  } });
}

function cookie(response: Response) {
  const header = response.headers.get('set-cookie') ?? '';
  assert.match(header, /HttpOnly/i);
  assert.match(header, /SameSite=strict/i);
  assert.match(header, /Secure/i);
  assert.match(header, /Path=\/api\/pilot/i);
  assert.ok(!header.includes(signedToken) && !header.includes(password));
  return header.split(';')[0];
}

test('visitor tokens stay server-side; proxy scope, logout, and stable browser quota binding', async t => {
  const env = { NEXT_PUBLIC_MASTERMIND_MODE: 'live', NEXT_PUBLIC_MASTERMIND_PUBLIC_PILOT: 'true',
    NEXT_PUBLIC_SUPABASE_URL: supabase, NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: 'sb_publishable_fixture',
    NEXT_PUBLIC_MASTERMIND_API_URL: api, MASTERMIND_PILOT_WEB_ORIGIN: web,
    MASTERMIND_PILOT_COOKIE_KEY: Buffer.alloc(32, 9).toString('base64url'),
    MASTERMIND_PILOT_ACCOUNTS: JSON.stringify(Object.fromEntries(Object.entries(ids).map(([role, id]) =>
      [role, { id, email: `${role}@example.test`, password }]))) };
  const before = Object.fromEntries(Object.keys(env).map(k => [k, process.env[k]]));
  Object.assign(process.env, env);
  const original = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = original;
    for (const [k, v] of Object.entries(before)) if (v === undefined) delete process.env[k]; else process.env[k] = v;
  });
  let calls = 0;
  let current: keyof typeof ids = 'alex';
  const bindings: { p_persona: string; p_visitor: string }[] = [];
  globalThis.fetch = async (input, init) => {
    calls++;
    const url = String(input);
    assert.equal(init?.redirect, 'error');
    assert.equal(init?.cache, 'no-store');
    if (url === `${supabase}/auth/v1/token?grant_type=password`) {
      const { email, password: actual } = JSON.parse(String(init?.body));
      assert.equal(actual, password);
      current = email.split('@')[0];
      return Response.json({ access_token: signedToken, refresh_token: 'never-returned', expires_in: 3600, user: { id: ids[current] } });
    }
    assert.equal(new Headers(init?.headers).get('authorization'), `Bearer ${signedToken}`);
    if (url === `${supabase}/rest/v1/rpc/register_pilot_session`) {
      assert.equal(new Headers(init?.headers).get('apikey'), 'sb_publishable_fixture');
      bindings.push(JSON.parse(String(init?.body)));
      return Response.json(true);
    }
    assert.equal(url, `${api}/v1/ask`);
    assert.equal(new Headers(init?.headers).get('idempotency-key'), 'fictional-key');
    assert.equal(init?.body, '{"fictional":true}');
    return Response.json({ fixture: 'only upstream action' }, { headers: { 'Set-Cookie': 'do-not-forward=1' } });
  };
  const { handlePilot } = await import('../lib/pilot-server');
  const attempt = (role: string, cookies?: string, origin = web) => handlePilot(request('POST', '',
    { body: JSON.stringify({ role }), cookie: cookies, origin }), []);
  assert.equal((await attempt('alex', undefined, 'https://other.example.test')).status, 403);
  assert.equal((await attempt('casey')).status, 400);
  assert.equal(calls, 0);

  const alex = await attempt('alex');
  assert.deepEqual(await alex.json(), { visitor: { id: ids.alex, role: 'alex' } });
  assert.equal(alex.headers.get('cache-control'), 'no-store');
  const alexCookie = cookie(alex);
  const blocked = await handlePilot(request('GET', '/v1/health', { cookie: alexCookie }), ['v1', 'health']);
  assert.equal(blocked.status, 404);
  const ask = (c?: string, origin = web) => handlePilot(request('POST', '/v1/ask',
    { cookie: c, origin, body: '{"fictional":true}', idempotency: 'fictional-key' }), ['v1', 'ask']);
  const tampered = `${alexCookie.slice(0, 21)}${alexCookie[21] === 'A' ? 'B' : 'A'}${alexCookie.slice(22)}`;
  assert.equal((await ask(tampered)).status, 401);
  assert.equal((await ask(alexCookie, 'https://other.example.test')).status, 403);
  const response = await ask(alexCookie);
  assert.deepEqual(await response.json(), { fixture: 'only upstream action' });
  assert.equal(response.headers.get('set-cookie'), null);

  const signedOut = await handlePilot(request('DELETE', '', { cookie: alexCookie, origin: web }), []);
  assert.deepEqual(await signedOut.json(), { visitor: null });
  const loggedOutCookie = cookie(signedOut);
  assert.equal((await ask(loggedOutCookie)).status, 401);
  const jordan = await attempt('jordan', loggedOutCookie);
  assert.deepEqual(await jordan.json(), { visitor: { id: ids.jordan, role: 'jordan' } });
  assert.equal(bindings.length, 2);
  assert.equal(bindings[0].p_visitor, bindings[1].p_visitor);
  assert.deepEqual(bindings.map(v => v.p_persona), ['alex', 'jordan']);
  assert.equal(calls, 5);
});

test('only the configured cron secret can ask the worker for the nightly reset', async t => {
  const cronSecret = 'c'.repeat(40);
  const wakeToken = 'w'.repeat(43);
  const worker = 'https://worker.example.test';
  const env = { NEXT_PUBLIC_MASTERMIND_MODE: 'live', NEXT_PUBLIC_MASTERMIND_PUBLIC_PILOT: 'true', CRON_SECRET: cronSecret,
    MASTERMIND_WORKER_WAKE_TOKEN: wakeToken, MASTERMIND_WORKER_URL: worker };
  const before = Object.fromEntries(Object.keys(env).map(k => [k, process.env[k]]));
  Object.assign(process.env, env);
  const original = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = original;
    for (const [k, v] of Object.entries(before)) if (v === undefined) delete process.env[k]; else process.env[k] = v;
  });
  const sent: { url: string; init?: RequestInit }[] = [];
  let status = 200;
  globalThis.fetch = async (input, init) => {
    sent.push({ url: String(input), init });
    return Response.json({ reset: 'done', passes: 1 }, { status });
  };
  const { runNightlyMaintenance } = await import('../lib/pilot-server');
  const cron = (authorization?: string) => runNightlyMaintenance(new NextRequest(`${web}/api/pilot-maintenance`,
    { headers: authorization ? { Authorization: authorization } : {} }));
  for (const header of [undefined, cronSecret, `Bearer ${cronSecret}x`, `Bearer ${'d'.repeat(40)}`]) {
    assert.equal((await cron(header)).status, 401);
  }
  assert.equal(sent.length, 0);
  const ok = await cron(`Bearer ${cronSecret}`);
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { status: 'done' });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, `${worker}/v1/wake`);
  assert.equal(sent[0].init?.method, 'POST');
  assert.equal(sent[0].init?.redirect, 'error');
  assert.equal(new Headers(sent[0].init?.headers).get('authorization'), `Bearer ${wakeToken}`);
  assert.equal(sent[0].init?.body, '{"nightly":true}');
  status = 503;
  assert.equal((await cron(`Bearer ${cronSecret}`)).status, 502);

  for (const [name, value] of [['CRON_SECRET', 'short'], ['MASTERMIND_WORKER_WAKE_TOKEN', 'short'],
    ['MASTERMIND_WORKER_URL', 'http://worker.example.test']] as const) {
    process.env[name] = value;
    assert.equal((await cron(`Bearer ${cronSecret}`)).status, 404);
    Object.assign(process.env, env);
  }
});
