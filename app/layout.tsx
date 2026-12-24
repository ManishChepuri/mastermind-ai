import type { Metadata } from 'next';
import './globals.css';
import './live.css';
import './visitor.css';
export const metadata: Metadata = process.env.NEXT_PUBLIC_MASTERMIND_MODE === 'live'
  ? { title: 'MasterMind | Project workspace', description: 'Find and check answers from your permitted project sources.', icons: { icon: '/favicon.svg' } }
  : {title:'MasterMind — Connected teams. Clear answers.',description:'A cross-team knowledge and communication workspace. Fictional hackathon demonstration.',icons:{icon:'/favicon.svg'}};
const fonts = 'https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,400;12..96,500;12..96,600;12..96,700&family=DM+Sans:wght@400;450;500;550;600;650;700&display=swap';

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      {process.env.NEXT_PUBLIC_MASTERMIND_MODE !== 'demo' &&
        <head><link rel="stylesheet" href={fonts} /></head>}
      <body>{children}</body>
    </html>
  );
}
