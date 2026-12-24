// These checks validate configuration, not the signature of any access token.
// Supabase Auth verifies the caller's token independently of the public API key.
export function trustedLiveOrigin(value: string, allowLoopback = true) {
  const url = new URL(value);
  const local = ['127.0.0.1', '[::1]'].includes(url.hostname);
  const validProtocol = url.protocol === 'https:' || (allowLoopback && local && url.protocol === 'http:');
  if (!validProtocol || (!allowLoopback && (local || url.hostname === 'localhost')) ||
      url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('Invalid service origin');
  }
  return url.origin;
}

export function isSupabasePublicKey(key: string) {
  if (key.startsWith('sb_publishable_')) return key.length > 'sb_publishable_'.length;
  const segments = key.split('.');
  if (segments.length !== 3 || !segments.every(segment => /^[A-Za-z0-9_-]+$/.test(segment))) return false;
  try {
    return JSON.parse(atob(segments[1].replaceAll('-', '+').replaceAll('_', '/'))).role === 'anon';
  } catch {
    return false;
  }
}

export function validateNativeEnvironment(env: Readonly<Record<string, string | undefined>>) {
  const vercel = env.VERCEL === '1';
  const mode = env.NEXT_PUBLIC_MASTERMIND_MODE;
  if ((vercel || mode) && mode !== 'live' && mode !== 'demo') {
    throw new Error('Set NEXT_PUBLIC_MASTERMIND_MODE to "demo" for the public visitor demo or "live" for the authenticated pilot.');
  }
  if (mode !== 'live') return;
  for (const name of ['NEXT_PUBLIC_SUPABASE_URL', 'NEXT_PUBLIC_MASTERMIND_API_URL']) {
    try {
      trustedLiveOrigin(env[name] ?? '', !vercel);
    } catch {
      // Do not echo invalid settings in build diagnostics.
      throw new Error(`${name} must be a trusted service origin${vercel ? ' (HTTPS, not loopback)' : ''}.`);
    }
  }
  if (!isSupabasePublicKey(env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? '')) {
    throw new Error('NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY must be a publishable or legacy anon key.');
  }
}
