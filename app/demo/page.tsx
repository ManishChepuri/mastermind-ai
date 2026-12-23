import type { Metadata } from 'next';
import DemoWorkspace from '../components/DemoWorkspace';

export const metadata: Metadata = {
  title: 'MasterMind | Visitor demo',
  description: 'Try a fictional cross-team handoff in your own browser workspace. No account needed.',
};

export default function VisitorDemoPage() {
  return <DemoWorkspace visitor />;
}
