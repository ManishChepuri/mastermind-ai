'use client';

import Mark from './components/BrandMark';
import DemoWorkspace from './components/DemoWorkspace';
import LiveWorkspace from './components/LiveWorkspace';

export default function Home() {
  return process.env.NEXT_PUBLIC_MASTERMIND_MODE === 'live'
    ? <LiveWorkspace brand={<Mark />} />
    : <DemoWorkspace />;
}
