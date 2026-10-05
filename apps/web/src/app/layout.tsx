import type { Metadata } from 'next';
import Link from 'next/link';
import './globals.css';

export const metadata: Metadata = {
  title: 'YouTube Shorts Factory',
  description: 'Local-first long-video to Shorts pipeline',
};

const NAV = [
  { href: '/', label: 'Dashboard' },
  { href: '/projects', label: 'Projects' },
  { href: '/jobs', label: 'Jobs' },
  { href: '/shorts', label: 'Shorts' },
  { href: '/settings', label: 'Settings' },
];

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">

      <body>
        <div className="shell">
          <nav className="sidebar">
            <strong style={{ display: 'block', padding: '8px 10px' }}>
              Shorts Factory
            </strong>
            {NAV.map((item) => (
              <Link key={item.href} href={item.href}>
                {item.label}
              </Link>
            ))}
          </nav>
          <main>{children}</main>
        </div>
      </body>
    </html>
  );
}
