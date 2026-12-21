'use client';

import { useState, type ReactNode } from 'react';
import { humanize } from '@/components/ui';

/* ── Inline SVG Icons ─────────────────────────────────────────────────── */

export function IconRefresh({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 12a9 9 0 1 1-2.64-6.36" />
      <path d="M21 3v6h-6" />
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

export function IconSearch({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="11" cy="11" r="8" />
      <path d="m21 21-4.35-4.35" />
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

export function IconCheck({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polyline points="20 6 9 17 4 12" />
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

export function IconEye({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

export function IconEyeOff({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
      <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
      <line x1="1" y1="1" x2="23" y2="23" />
    </svg>
  );
}

export function IconUpload({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="17 8 12 3 7 8" />
      <line x1="12" y1="3" x2="12" y2="15" />
    </svg>
  );
}

export function IconTrash({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polyline points="3 6 5 6 21 6" />
      <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
    </svg>
  );
}

/* ── Shared Premium Light Primitives ──────────────────────────────────── */

export function StatusBadge({
  status,
  label,
}: {
  status: string;
  label?: string;
}) {
  const s = status.toLowerCase();
  const isOk = s === 'healthy' || s === 'ready' || s === 'active' || s === 'enabled';
  const isWarn = s === 'degraded' || s === 'warning' || s === 'checking';
  const isErr = s === 'unavailable' || s === 'unhealthy' || s === 'failed' || s === 'error' || s === 'missing';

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

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${toneClass}`}
    >
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotClass}`} />
      {label ?? humanize(status)}
    </span>
  );
}

export function SectionCard({
  id,
  title,
  subtitle,
  right,
  children,
  className = '',
}: {
  id?: string;
  title: string;
  subtitle?: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      id={id}
      className={`scroll-mt-20 overflow-hidden rounded-xl border border-slate-800/90 bg-[#19212e] shadow-sm ${className}`}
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
        {right ? <div className="flex flex-wrap items-center gap-2">{right}</div> : null}
      </div>
      <div className="p-5">{children}</div>
    </section>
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

export function LightSuccessBanner({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div
      role="status"
      className="flex items-center gap-2 rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3.5 py-2.5 text-xs font-medium text-emerald-300"
    >
      <IconCheck className="h-4 w-4 shrink-0 text-emerald-400" />
      <span>{message}</span>
    </div>
  );
}

/** Lightweight inline two-click confirmation for destructive actions. */
export function InlineConfirmButton({
  label,
  confirmLabel = 'Confirm',
  busyLabel = 'Working…',
  busy = false,
  disabled = false,
  onConfirm,
  variant = 'danger',
}: {
  label: string;
  confirmLabel?: string;
  busyLabel?: string;
  busy?: boolean;
  disabled?: boolean;
  onConfirm: () => Promise<void> | void;
  variant?: 'danger' | 'secondary';
}) {
  const [confirming, setConfirming] = useState(false);

  if (confirming) {
    return (
      <span className="inline-flex items-center gap-1.5">
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setConfirming(false);
            await onConfirm();
          }}
          className="inline-flex items-center gap-1 rounded-lg border-0 bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-rose-700 focus-visible:outline-2 focus-visible:outline-rose-600 disabled:opacity-50"
        >
          {busy ? busyLabel : confirmLabel}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => setConfirming(false)}
          className="inline-flex items-center rounded-lg border border-slate-800 bg-[#19212e] px-2.5 py-1.5 text-xs font-medium text-slate-400 transition hover:bg-slate-800"
        >
          Cancel
        </button>
      </span>
    );
  }

  const baseClass =
    variant === 'danger'
      ? 'border border-rose-500/25 bg-rose-500/10 text-rose-300 hover:bg-rose-500/150/20'
      : 'border border-slate-800 bg-[#19212e] text-slate-300 hover:border-slate-700 hover:bg-slate-800';

  return (
    <button
      type="button"
      disabled={disabled || busy}
      onClick={() => setConfirming(true)}
      className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-45 ${baseClass}`}
    >
      {busy ? busyLabel : label}
    </button>
  );
}
