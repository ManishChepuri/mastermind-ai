import type { NextRequest } from 'next/server';
import { runNightlyMaintenance } from '@/lib/pilot-server';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export const maxDuration = 300;

export function GET(request: NextRequest) {
  return runNightlyMaintenance(request);
}
