'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useAuth } from '@/components/auth-gate';

type NavItem = { href: string; label: string; icon: keyof typeof ICONS };
type NavGroup = { title: string; items: NavItem[] };

const ICONS = {
  autopilot: 'm13 2-9 11h7l-1 9 10-12h-7l1-8z',
  projects: 'M3 7h18v13H3z M3 7V4h7l2 3',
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
      { href: '/', label: 'Autopilot', icon: 'autopilot' },
      { href: '/projects', label: 'Projects', icon: 'projects' },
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
  if (href === '/') return pathname === '/' || pathname === '/autopilot' || pathname.startsWith('/autopilot/');
  return pathname === href || pathname.startsWith(`${href}/`);
}

export default function Nav() {
  const pathname = usePathname();
  const { user, logout } = useAuth();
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
      {user && (
        <div className="sidebar-user">
          <div className="sidebar-user-row">
            <div className="sidebar-user-avatar" aria-hidden="true">
              {(user.display_name || user.username).slice(0, 2)}
            </div>
            <div className="sidebar-user-meta">
              <div className="sidebar-user-name">
                <span className="sidebar-user-name-text">
                  {user.display_name || user.username}
                </span>
                {user.is_admin && (
                  <span className="sidebar-user-badge">Admin</span>
                )}
              </div>
              <div className="sidebar-user-handle">@{user.username}</div>
            </div>
          </div>
          <button
            type="button"
            className="sidebar-logout-btn"
            onClick={() => void logout()}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4 M16 17l5-5-5-5 M21 12H9" />
            </svg>
            Sign out
          </button>
        </div>
      )}
    </nav>
  );
}
