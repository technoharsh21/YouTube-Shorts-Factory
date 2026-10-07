'use client';

import type { ReactNode } from 'react';

/* ── status tone mapping (backend statuses → colors) ─────────────────── */

const TONE: Record<string, 'ok' | 'err' | 'warn' | 'info' | 'running' | 'muted'> = {
  DONE: 'ok', SUCCEEDED: 'ok', COMPLETED: 'ok', APPROVED: 'ok', PUBLISHED: 'ok',
  SUCCEEDED_PARTIAL: 'warn', HEALTHY: 'ok', CONNECTED: 'ok', UPLOADED: 'ok',
  RUNNING: 'running', PROCESSING: 'running', RENDERING: 'running', IMPORTING: 'running',
  ANALYZING: 'running', TRANSCRIBING: 'running', IN_PROGRESS: 'running',
  PENDING: 'muted', QUEUED: 'muted', REGISTERED: 'muted', DRAFT: 'muted',
  PLANNED: 'muted', UNKNOWN: 'muted', DISABLED: 'muted', NOT_CONFIGURED: 'muted',
  IDLE: 'muted', READY: 'ok', DEGRADED: 'warn',
  NEEDS_REVIEW: 'warn', REQUESTED_CHANGES: 'warn', PARTIAL: 'warn',
  PENDING_REVIEW: 'warn', SCHEDULED: 'info', PAUSED: 'warn',
  FAILED: 'err', REJECTED: 'err', ERROR: 'err', CANCELLED: 'err',
  DISCONNECTED: 'err', UNAVAILABLE: 'err', MISSING: 'err',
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

export function Stat({ value, label, tone }: {
  value: ReactNode; label: ReactNode; tone?: 'ok' | 'warn' | 'err';
}) {
  return (
    <div className="stat">
      <div className={tone ? `value ${tone}` : 'value'}>{value}</div>
      <div className="label">{label}</div>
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
export function ActionButton({ children, onClick, variant, disabled, title }: {
  children: ReactNode;
  onClick: () => Promise<unknown> | void;
  variant?: 'secondary' | 'danger';
  disabled?: boolean;
  title?: string;
}) {
  return (
    <button
      className={variant ?? ''}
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
