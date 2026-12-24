import type { NextRequest } from 'next/server';
import { handlePilot } from '@/lib/pilot-server';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

type Context = { params: Promise<{ path?: string[] }> };

async function pilot(request: NextRequest, context: Context) {
  const { path = [] } = await context.params;
  return handlePilot(request, path);
}

export { pilot as GET, pilot as POST, pilot as DELETE };
