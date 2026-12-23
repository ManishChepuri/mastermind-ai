import type { Metadata } from 'next';
import './globals.css';
import './live.css';
import './visitor.css';
export const metadata: Metadata = process.env.NEXT_PUBLIC_MASTERMIND_MODE === 'live'
  ? { title: 'MasterMind | Project workspace', description: 'Find and check answers from your permitted project sources.', icons: { icon: '/favicon.svg' } }
  : {title:'MasterMind — Connected teams. Clear answers.',description:'A cross-team knowledge and communication workspace. Fictional hackathon demonstration.',icons:{icon:'/favicon.svg'}};
export default function RootLayout({children}:{children:React.ReactNode}){return <html lang="en"><body>{children}</body></html>;}
