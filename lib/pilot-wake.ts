// The connected pilot's API scales to zero when idle, so the first request after a quiet period starts it.
// Measured over HTTPS from a scaled-to-zero API; see docs/PUBLIC_PILOT.md#availability.
export const pilotWakeSeconds = 20;
// Answers faster than this come from an API that is already awake, so no wake-up notice flashes.
export const wakeNoticeDelayMs = 1500;
// A user who has not interacted for this long stops background refreshes, so an open tab lets the API sleep.
export const idleRefreshMs = 5 * 60_000;
const giveUpMs = 120_000;
const retryMs = 2000;

export type WakeStatus = 'checking' | 'waking' | 'ready' | 'unavailable';

function pause(ms: number, signal: AbortSignal) {
  return new Promise<void>(resolve => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
  });
}

/** Resolves true once the API answers its health check, or false after the give-up limit or on abort. */
export async function waitForLiveApi(health: (signal: AbortSignal) => Promise<void>, signal: AbortSignal,
  { now = Date.now, wait = pause, limitMs = giveUpMs } = {}) {
  const started = now();
  while (!signal.aborted) {
    const remaining = limitMs - (now() - started);
    if (remaining <= 0) return false;
    try {
      await health(AbortSignal.any([signal, AbortSignal.timeout(remaining)]));
      return !signal.aborted;
    } catch {
      // Starting replicas can refuse or reset connections; keep trying until the limit.
      if (signal.aborted || now() - started + retryMs >= limitMs) return false;
      await wait(retryMs, signal);
    }
  }
  return false;
}
