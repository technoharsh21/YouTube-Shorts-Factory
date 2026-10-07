'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

type NavItem = { href: string; label: string };
type NavGroup = { title?: string; items: NavItem[] };

const GROUPS: NavGroup[] = [
  { items: [{ href: '/', label: 'Dashboard' }] },
  {
    title: 'Content',
    items: [
      { href: '/projects', label: 'Projects' },
      { href: '/batches', label: 'Batches' },
      { href: '/shorts', label: 'Shorts' },
      { href: '/jobs', label: 'Jobs' },
    ],
  },
  {
    title: 'Ops',
    items: [
      { href: '/youtube', label: 'YouTube' },
      { href: '/ai', label: 'AI and Models' },
      { href: '/offline', label: 'Offline AI' },
    ],
  },
  { items: [{ href: '/settings', label: 'Settings' }] },
];

function isActive(pathname: string, href: string): boolean {
  if (href === '/') return pathname === '/';
  return pathname === href || pathname.startsWith(`${href}/`);
}

export default function Nav() {
  const pathname = usePathname();
  return (
    <nav className="sidebar" aria-label="Main navigation">
      <strong className="brand">Shorts Factory</strong>
      {GROUPS.map((group, gi) => (
        <div key={group.title ?? `nav-${gi}`}>
          {group.title ? (
            <div className="nav-group">{group.title}</div>
          ) : null}
          {group.items.map((item) => {
            const active = isActive(pathname, item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={active ? 'active' : undefined}
                aria-current={active ? 'page' : undefined}
              >
                {item.label}
              </Link>
            );
          })}
        </div>
      ))}
    </nav>
  );
}
