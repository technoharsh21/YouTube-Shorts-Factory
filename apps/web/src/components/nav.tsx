'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

type NavItem = { href: string; label: string; icon: string };
type NavGroup = { title: string; items: NavItem[] };

const GROUPS: NavGroup[] = [
  {
    title: 'Workspace',
    items: [
      { href: '/', label: 'Dashboard', icon: '◧' },
      { href: '/autopilot', label: 'Autopilot', icon: '⚡' },
      { href: '/projects', label: 'Projects', icon: '▣' },
      { href: '/batches', label: 'Batches', icon: '≡' },
      { href: '/shorts', label: 'Shorts', icon: '▯' },
      { href: '/jobs', label: 'Jobs', icon: '◷' },
    ],
  },

  {
    title: 'Manage',
    items: [
      { href: '/youtube', label: 'YouTube', icon: '▶' },
      { href: '/ai', label: 'AI and Models', icon: '✦' },
      { href: '/offline', label: 'Offline AI', icon: '⌁' },
    ],
  },
  {
    title: 'System',
    items: [{ href: '/settings', label: 'Settings', icon: '⚙' }],
  },
];

function isActive(pathname: string, href: string): boolean {
  if (href === '/') return pathname === '/';
  return pathname === href || pathname.startsWith(`${href}/`);
}

export default function Nav() {
  const pathname = usePathname();
  return (
    <nav className="sidebar" aria-label="Main navigation">
      <Link href="/" className="sidebar-brand">
        <span className="sidebar-brand-icon" aria-hidden>▯</span>
        <span className="sidebar-brand-text">
          Shorts Factory
          <span>Production studio</span>
        </span>
      </Link>
      {GROUPS.map((group) => (
        <div key={group.title} className="sidebar-group">
          <div className="sidebar-group-label">{group.title}</div>
          <div className="sidebar-nav">
            {group.items.map((item) => {
              const active = isActive(pathname, item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={active ? 'sidebar-link active' : 'sidebar-link'}
                  aria-current={active ? 'page' : undefined}
                >
                  <span className="sidebar-link-icon" aria-hidden>{item.icon}</span>
                  {item.label}
                </Link>
              );
            })}
          </div>
        </div>
      ))}
    </nav>
  );
}
