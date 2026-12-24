import type { NextConfig } from 'next';
import { validateNativeEnvironment } from './lib/live-config';

validateNativeEnvironment(process.env);

const nextConfig: NextConfig = process.env.NEXT_PUBLIC_MASTERMIND_MODE === 'demo'
  ? { redirects: async () => [{ source: '/', destination: '/demo', permanent: false }] }
  : {};

export default nextConfig;
