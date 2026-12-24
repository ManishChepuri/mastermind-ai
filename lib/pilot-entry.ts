import { z } from 'zod';

export const pilotRoles = ['alex', 'jordan', 'priya'] as const;
export const pilotRole = z.enum(pilotRoles);
export type PilotRole = z.infer<typeof pilotRole>;
export const pilotPersonas: Record<PilotRole, { name: string; focus: string }> = {
  alex: { name: 'Alex', focus: 'Ask a question' },
  jordan: { name: 'Jordan', focus: 'Review a handoff' },
  priya: { name: 'Priya', focus: 'Find an approved answer' },
};

export const pilotIdentity = z.object({ id: z.string().uuid(), role: pilotRole });
export type PilotIdentity = z.infer<typeof pilotIdentity>;
export const pilotSession = z.object({ visitor: pilotIdentity.nullable() });
export const pilotSessionMarker = 'mastermind-pilot-cookie';
export const pilotEntryPath = '/api/pilot';
export const publicPilotEnabled = process.env.NEXT_PUBLIC_MASTERMIND_MODE === 'live' &&
  process.env.NEXT_PUBLIC_MASTERMIND_PUBLIC_PILOT === 'true';
