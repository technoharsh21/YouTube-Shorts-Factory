'use client';

import { useState, type ReactNode } from 'react';

/* ── status tone mapping (backend statuses → colors) ─────────────────── */

const TONE: Record<string, 'ok' | 'err' | 'warn' | 'info' | 'running' | 'muted'> = {
  DONE: 'ok', SUCCEEDED: 'ok', COMPLETED: 'ok', APPROVED: 'ok', PUBLISHED: 'ok',
  SUCCEEDED_PARTIAL: 'warn', HEALTHY: 'ok', CONNECTED: 'ok', UPLOADED: 'ok',
  RUNNING: 'running', PROCESSING: 'running', RENDERING: 'running', IMPORTING: 'running',
  ANALYZING: 'running', TRANSCRIBING: 'running', IN_PROGRESS: 'running',
  CHECKING: 'running',
  PENDING: 'muted', QUEUED: 'muted', REGISTERED: 'muted', DRAFT: 'muted',
  PLANNED: 'muted', UNKNOWN: 'muted', DISABLED: 'muted', NOT_CONFIGURED: 'muted',
  IDLE: 'muted', READY: 'ok', DEGRADED: 'warn',
  NEEDS_REVIEW: 'warn', REQUESTED_CHANGES: 'warn', PARTIAL: 'warn',
  PENDING_REVIEW: 'warn', SCHEDULED: 'info', PAUSED: 'warn',
  FAILED: 'err', REJECTED: 'err', ERROR: 'err', CANCELLED: 'err',
  DISCONNECTED: 'err', UNAVAILABLE: 'err', MISSING: 'err', UNHEALTHY: 'err',
};

export function toneFor(status: string): 'ok' | 'err' | 'warn' | 'info' | 'running' | 'muted' {
  return TONE[status?.toUpperCase()] ?? 'muted';
}

export function humanize(status: string): string {
  return status
    .toLowerCase()
    .split(/[_\s]+/)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

/* ── primitives ───────────────────────────────────────────────────────── */

export function PageHeader({ title, subtitle, actions }: {
  title: ReactNode; subtitle?: ReactNode; actions?: ReactNode;
}) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        {subtitle ? <p className="sub">{subtitle}</p> : null}
      </div>
      {actions ? <div className="btn-row">{actions}</div> : null}
    </div>
  );
}

export function Card({ title, children, actions }: {
  title?: ReactNode; children: ReactNode; actions?: ReactNode;
}) {
  return (
    <section className="card">
      {(title || actions) && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: title ? 12 : 0 }}>
          {title ? <h2 className="card-title" style={{ margin: 0 }}>{title}</h2> : <span />}
          {actions ? <div className="btn-row">{actions}</div> : null}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ value, label, sub, tone }: {
  value: ReactNode; label: ReactNode; sub?: ReactNode; tone?: 'ok' | 'warn' | 'err';
}) {
  return (
    <div className="stat">
      <div className={tone ? `value ${tone}` : 'value'}>{value}</div>
      <div className="label">{label}</div>
      {sub ? <div className="stat-sub">{sub}</div> : null}
    </div>
  );
}

export function Badge({ status, label }: { status: string; label?: string }) {
  return <span className={`badge ${toneFor(status)}`}>{label ?? humanize(status)}</span>;
}

export function ProgressBar({ fraction }: { fraction: number }) {
  const pct = Math.max(0, Math.min(1, fraction)) * 100;
  return (
    <div className="progress" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${pct}%` }} />
    </div>
  );
}

export function EmptyState({ title, hint, action }: {
  title: string; hint?: ReactNode; action?: ReactNode;
}) {
  return (
    <div className="empty">
      <div className="title">{title}</div>
      {hint ? <div>{hint}</div> : null}
      {action ? <div style={{ marginTop: 12 }} className="btn-row" >{action}</div> : null}
    </div>
  );
}

export function ErrorState({ error, onRetry }: {
  error: { message: string } | null; onRetry?: () => void;
}) {
  if (!error) return null;
  return (
    <div className="error-box" role="alert">
      {error.message}
      {onRetry ? (
        <button className="secondary" style={{ marginLeft: 12 }} onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function Loading({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="loading">
      <span className="spinner" aria-hidden /> {label}
    </div>
  );
}

export function Success({ children }: { children: ReactNode }) {
  return <div className="success-box">{children}</div>;
}

/** Workflow checklist: ✓ done, ◉ current, ○ todo. */
export function Steps({ items }: {
  items: { label: string; state: 'done' | 'current' | 'todo'; detail?: string }[];
}) {
  const glyph = { done: '✓', current: '◉', todo: '○' } as const;
  return (
    <ol className="steps">
      {items.map((s) => (
        <li key={s.label}>
          <span className={s.state} aria-label={s.state}>{glyph[s.state]}</span>
          <span className={s.state}>{s.label}</span>
          {s.detail ? <span className="muted"> — {s.detail}</span> : null}
        </li>
      ))}
    </ol>
  );
}

/** Key/value detail list. Falsy rows are dropped. */
export function KV({ rows }: {
  rows: ([ReactNode, ReactNode] | null | undefined | false)[];
}) {
  const visible = rows.filter(
    (r): r is [ReactNode, ReactNode] => Boolean(r),
  );
  return (
    <dl className="kv">
      {visible.map(([k, v], i) => (
        <div key={i} style={{ display: 'contents' }}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Small action button helper: manages its own busy state + errors. */
export function ActionButton({ children, onClick, variant, disabled, title, style, className }: {
  children: ReactNode;
  onClick: () => Promise<unknown> | void;
  variant?: 'secondary' | 'danger';
  disabled?: boolean;
  title?: string;
  style?: import('react').CSSProperties;
  className?: string;
}) {
  return (
    <button
      className={`${variant ?? ''} ${className ?? ''}`.trim()}
      style={style}
      disabled={disabled}
      title={title}
      onClick={async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true;
        try {
          await onClick();
        } finally {
          btn.disabled = false;
        }
      }}
    >
      {children}
    </button>
  );
}

/* ── new primitives (design-system phase) ─────────────────────────────── */

/** Segmented tab bar with proper a11y roles. */
export function Tabs<T extends string>({ tabs, active, onChange }: {
  tabs: { id: T; label: ReactNode }[];
  active: T;
  onChange: (id: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          type="button"
          aria-selected={active === t.id}
          className={active === t.id ? 'tab-btn active' : 'tab-btn'}
          onClick={() => onChange(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** Compact inline label. */
export function Chip({ children, tone }: {
  children: ReactNode; tone?: 'good' | 'mid' | 'low';
}) {
  return (
    <span className={tone ? `chip score-${tone}` : 'chip'}>{children}</span>
  );
}

/** 0..1 score rendered as bar + number. */
export function ScoreBar({ value, max = 1, label }: {
  value: number; max?: number; label?: string;
}) {
  const frac = max > 0 ? Math.max(0, Math.min(1, value / max)) : 0;
  const level = frac >= 0.7 ? 'good' : frac >= 0.4 ? 'mid' : 'low';
  return (
    <div className="score-bar-wrap" role="img"
      aria-label={label ? `${label}: ${value.toFixed(2)} of ${max}` : `${Math.round(frac * 100)}%`}
    >
      <div className="score-bar-track">
        <div className={`score-bar-fill ${level}`} style={{ width: `${frac * 100}%` }} />
      </div>
      <span className={`score-bar-val ${level}`}>{value.toFixed(2)}</span>
    </div>
  );
}

/** Collapsible section: title row toggles body. */
export function Details({ title, children, defaultOpen = false }: {
  title: ReactNode; children: ReactNode; defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <button
        type="button"
        className="ghost"
        style={{ width: '100%', justifyContent: 'space-between', padding: '8px 0' }}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span style={{ color: 'var(--text)', fontWeight: 600 }}>{title}</span>
        <span className={`collapsible-chevron${open ? ' open' : ''}`} aria-hidden>▼</span>
      </button>
      {open ? <div className="collapsible-body">{children}</div> : null}
    </div>
  );
}

/** Loading placeholder block. */
export function Skeleton({ height = 16, width }: { height?: number; width?: string | number }) {
  return <div className="skeleton" style={{ height, width: width ?? '100%' }} aria-hidden />;
}

/** Skeleton rows for tables/lists while loading. */
export function SkeletonRows({ rows = 3 }: { rows?: number }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {Array.from({ length: rows }, (_, i) => <Skeleton key={i} height={44} />)}
    </div>
  );
}

/**
 * Batch production dots: filled = done, hollow = remaining.
 * Purely derived from real counts — no fake progress.
 */
export function ProgressDots({ done, total }: { done: number; total: number }) {
  const d = Math.max(0, Math.min(done, total));
  return (
    <span className="mono" style={{ letterSpacing: 2 }} aria-label={`${d} of ${total}`}>
      {'●'.repeat(d)}{'○'.repeat(Math.max(0, total - d))} {d} / {total}
    </span>
  );
}

export function Warning({ children }: { children: ReactNode }) {
  return <div className="warning-box">{children}</div>;
}

/** Media glyph for download actions (video, thumbnail, subtitles). */
export function MediaIcon({ kind }: { kind: 'video' | 'thumbnail' | 'subtitles' }) {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {kind === 'video' ? (
        <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="m10 9 5 3-5 3Z" /></>
      ) : kind === 'thumbnail' ? (
        <><rect x="3" y="4" width="18" height="16" rx="2" /><circle cx="8.5" cy="9.5" r="1.5" /><path d="m21 15-5-5-9 9" /></>
      ) : (
        <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M7 12h4M13 12h4M7 15h6M15 15h2" /></>
      )}
    </svg>
  );
}
