'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

type NavItem = { href: string; label: string; icon: keyof typeof ICONS };
type NavGroup = { title: string; items: NavItem[] };

const ICONS = {
  dashboard: 'M3 3h8v8H3z M13 3h8v5h-8z M13 10h8v11h-8z M3 13h8v8H3z',
  autopilot: 'm13 2-9 11h7l-1 9 10-12h-7l1-8z',
  projects: 'M3 7h18v13H3z M3 7V4h7l2 3',
  batches: 'M8 6h13 M8 12h13 M8 18h13 M3 6h.01 M3 12h.01 M3 18h.01',
  shorts: 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M10 9l5 3-5 3z',
  jobs: 'M12 6v6l4 2 M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z',
  ai: 'M12 2l1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8z M19 17l.7 2.3L22 20l-2.3.7L19 23l-.7-2.3L16 20l2.3-.7z',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19.4 15l1.4 1.1-1.5 2.6-1.7-.7a8 8 0 0 1-2.2 1.3l-.3 1.8h-3l-.3-1.8a8 8 0 0 1-2.2-1.3l-1.7.7-1.5-2.6L7.8 15a8 8 0 0 1 0-2.6l-1.4-1.1 1.5-2.6 1.7.7a8 8 0 0 1 2.2-1.3l.3-1.8h3l.3 1.8a8 8 0 0 1 2.2 1.3l1.7-.7 1.5 2.6-1.4 1.1a8 8 0 0 1 0 2.6z',
} as const;

function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICONS[name]} />
    </svg>
  );
}

const GROUPS: NavGroup[] = [
  {
    title: 'Workspace',
    items: [
      { href: '/', label: 'Dashboard', icon: 'dashboard' },
      { href: '/autopilot', label: 'Autopilot', icon: 'autopilot' },
      { href: '/projects', label: 'Projects', icon: 'projects' },
      { href: '/batches', label: 'Batches', icon: 'batches' },
      { href: '/shorts', label: 'Shorts', icon: 'shorts' },
      { href: '/jobs', label: 'Jobs', icon: 'jobs' },
    ],
  },

  {
    title: 'Manage',
    items: [
      { href: '/ai', label: 'AI and Models', icon: 'ai' },
    ],
  },
  {
    title: 'System',
    items: [{ href: '/settings', label: 'Settings', icon: 'settings' }],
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
        <span className="sidebar-brand-icon"><Icon name="shorts" /></span>
        <span className="sidebar-brand-text">
          Shorts Factory
          <span>Production workspace</span>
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
                  <span className="sidebar-link-icon"><Icon name={item.icon} /></span>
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
