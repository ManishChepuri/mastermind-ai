import type { NextConfig } from 'next';
import { validateNativePilotEnvironment } from './lib/live-config';

validateNativePilotEnvironment(process.env);

const nextConfig: NextConfig = {};

export default nextConfig;
