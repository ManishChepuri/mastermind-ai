import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import DemoWorkspace from '../components/DemoWorkspace';

export const metadata: Metadata = {
  title: 'MasterMind | Visitor demo',
  description: 'Try a fictional cross-team handoff in your own browser workspace. No account needed.',
};

export default function VisitorDemoPage() {
  // The connected pilot offers its own fictional sign-in; its build does not ship the simulated workspace or Jira board.
  if (process.env.NEXT_PUBLIC_MASTERMIND_MODE === 'live') notFound();
  return <DemoWorkspace visitor />;
}
