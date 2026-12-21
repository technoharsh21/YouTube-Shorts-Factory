'use client';

import type { ReactNode } from 'react';
import { humanize } from '@/components/ui';

/* ── Inline SVG Icons (no extra dependencies) ─────────────────────────── */

export function IconRefresh({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 12a9 9 0 1 1-2.64-6.36" />
      <path d="M21 3v6h-6" />
    </svg>
  );
}

export function IconActivity({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
    </svg>
  );
}

export function IconServer({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2" y="3" width="20" height="7" rx="2" />
      <rect x="2" y="14" width="20" height="7" rx="2" />
      <path d="M6 6.5h.01M6 17.5h.01" />
    </svg>
  );
}

export function IconGitBranch({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <line x1="6" y1="3" x2="6" y2="15" />
      <circle cx="18" cy="6" r="3" />
      <circle cx="6" cy="18" r="3" />
      <path d="M18 9a9 9 0 0 1-9 9" />
    </svg>
  );
}

export function IconShield({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
      <path d="m9 12 2 2 4-4" />
    </svg>
  );
}

export function IconLock({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="11" width="18" height="11" rx="2" />
      <path d="M7 11V7a5 5 0 0 1 10 0v4" />
    </svg>
  );
}

export function IconSearch({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="11" cy="11" r="8" />
      <path d="m21 21-4.35-4.35" />
    </svg>
  );
}

export function IconUpload({ className = 'h-5 w-5' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="17 8 12 3 7 8" />
      <line x1="12" y1="3" x2="12" y2="15" />
    </svg>
  );
}

export function IconVolume({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
      <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
      <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
    </svg>
  );
}

export function IconX({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M18 6 6 18M6 6l12 12" />
    </svg>
  );
}

export function IconSpinner({ className = 'h-4 w-4 animate-spin' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
      <path className="opacity-90" fill="currentColor" d="M4 12a8 8 0 0 1 8-8v3a5 5 0 0 0-5 5H4z" />
    </svg>
  );
}

/* ── Premium Light UI Primitives ──────────────────────────────────────── */

export function StatusBadge({
  status,
  label,
  size = 'md',
}: {
  status: string;
  label?: string;
  size?: 'sm' | 'md';
}) {
  const s = status.toLowerCase();
  const isOk = s === 'healthy' || s === 'ready' || s === 'active' || s === 'operational';
  const isWarn = s === 'degraded' || s === 'warning' || s === 'checking';
  const isErr = s === 'unavailable' || s === 'unhealthy' || s === 'failed' || s === 'error';

  const toneClass = isOk
    ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-300'
    : isWarn
      ? 'border-amber-500/25 bg-amber-500/10 text-amber-300'
      : isErr
        ? 'border-rose-500/25 bg-rose-500/10 text-rose-300'
        : 'border-slate-800 bg-slate-800 text-slate-400';

  const dotClass = isOk
    ? 'bg-emerald-500'
    : isWarn
      ? 'bg-amber-500 animate-pulse'
      : isErr
        ? 'bg-rose-500'
        : 'bg-slate-400';

  const padClass = size === 'sm' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-0.5 text-xs';

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border font-medium whitespace-nowrap ${padClass} ${toneClass}`}
    >
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotClass}`} />
      {label ?? humanize(status)}
    </span>
  );
}

export function RoleBadge({ role }: { role: string }) {
  const r = role.toLowerCase();
  const cls =
    r === 'vlm'
      ? 'border-blue-500/30 bg-blue-500/15 text-blue-300'
      : r === 'llm'
        ? 'border-slate-800 bg-slate-800 text-slate-300'
        : 'border-slate-800 bg-[#111722] text-slate-400';
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${cls}`}
    >
      {role || '—'}
    </span>
  );
}

export function CapabilityChips({ caps }: { caps: string[] }) {
  if (caps.length === 0) return <span className="text-xs text-slate-400">—</span>;
  return (
    <div className="flex flex-wrap gap-1.5">
      {caps.map((c) => (
        <span
          key={c}
          className="inline-flex items-center rounded-md border border-slate-800 bg-[#111722] px-2 py-0.5 text-xs font-medium text-slate-300"
        >
          {humanize(c)}
        </span>
      ))}
    </div>
  );
}

export function LatencyMeter({ ms }: { ms?: number | null }) {
  if (ms == null) {
    return <span className="font-mono text-xs text-slate-400">—</span>;
  }
  const pct = Math.min(100, Math.max(8, Math.round((ms / 2500) * 100)));
  const barColor =
    ms < 600 ? 'bg-emerald-500' : ms < 1500 ? 'bg-amber-500' : 'bg-rose-500';
  return (
    <div className="flex items-center gap-2.5">
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-slate-800">
        <div
          className={`h-full rounded-full transition-all duration-300 ${barColor}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="font-mono text-xs font-medium whitespace-nowrap tabular-nums text-slate-300">
        {ms.toLocaleString()} ms
      </span>
    </div>
  );
}

export function SectionCard({
  title,
  subtitle,
  right,
  children,
  className = '',
}: {
  title: string;
  subtitle?: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`overflow-hidden rounded-xl border border-slate-800/90 bg-[#19212e] shadow-sm ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 bg-[#111722]/60 px-5 py-4">
        <div className="min-w-0">
          <h2 className="m-0 text-[15px] font-semibold tracking-tight text-slate-100">
            {title}
          </h2>
          {subtitle && (
            <p className="m-0 mt-0.5 text-xs text-slate-400">{subtitle}</p>
          )}
        </div>
        {right ? <div className="flex items-center gap-2">{right}</div> : null}
      </div>
      <div className="p-5">{children}</div>
    </section>
  );
}

export function OverviewCard({
  icon,
  label,
  value,
  sub,
  tone = 'default',
}: {
  icon: ReactNode;
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  tone?: 'default' | 'ok' | 'warn' | 'err';
}) {
  const valueTone =
    tone === 'ok'
      ? 'text-emerald-400'
      : tone === 'warn'
        ? 'text-amber-400'
        : tone === 'err'
          ? 'text-rose-400'
          : 'text-slate-100';

  const iconBg =
    tone === 'ok'
      ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25'
      : tone === 'warn'
        ? 'bg-amber-500/10 text-amber-400 border-amber-500/25'
        : tone === 'err'
          ? 'bg-rose-500/10 text-rose-400 border-rose-500/25'
          : 'bg-blue-500/15 text-blue-400 border-blue-500/25';

  return (
    <div className="rounded-xl border border-slate-800/90 bg-[#19212e] p-4 shadow-sm transition-colors hover:border-slate-700">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-slate-400">{label}</span>
        <span className={`inline-flex h-7 w-7 items-center justify-center rounded-lg border ${iconBg}`}>
          {icon}
        </span>
      </div>
      <div className={`mt-2 text-2xl font-semibold tracking-tight tabular-nums ${valueTone}`}>
        {value}
      </div>
      {sub ? <div className="mt-1 truncate text-xs text-slate-400" title={typeof sub === 'string' ? sub : undefined}>{sub}</div> : null}
    </div>
  );
}

export function LightLoading({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="flex items-center gap-2.5 py-6 text-sm text-slate-400">
      <IconSpinner className="h-4 w-4 animate-spin text-blue-400" />
      <span>{label}</span>
    </div>
  );
}

export function LightErrorState({
  error,
  onRetry,
}: {
  error: { message: string } | null;
  onRetry?: () => void;
}) {
  if (!error) return null;
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-500/25 bg-rose-500/10 px-4 py-3 text-sm text-rose-300"
    >
      <span>{error.message}</span>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-1 text-xs font-medium text-rose-300 transition hover:bg-rose-500/150/20"
        >
          Retry
        </button>
      )}
    </div>
  );
}
