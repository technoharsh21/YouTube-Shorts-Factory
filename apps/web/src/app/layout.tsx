import type { Metadata } from 'next';
import Nav from '@/components/nav';
import './globals.css';

export const metadata: Metadata = {
  title: 'YouTube Shorts Factory',
  description: 'Local-first long-video to Shorts pipeline',
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body suppressHydrationWarning>
        <a className="skip-link" href="#main-content">Skip to content</a>
        <div className="shell">
          <Nav />
          <main id="main-content" tabIndex={-1}>{children}</main>
        </div>
      </body>
    </html>
  );
}
