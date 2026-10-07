'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? 'http://127.0.0.1:8750';

/** Typed error carrying an actionable, human-readable message. */
export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

/** Extract an actionable message from a FastAPI error body. */
function messageFrom(status: number, body: unknown): string {
  const b = body as
    | { detail?: string | { msg?: string }[]; message?: string; reason?: string }
    | null;
  if (b && typeof b === 'object') {
    if (typeof b.detail === 'string') return b.detail;
    if (Array.isArray(b.detail) && b.detail[0]?.msg) return b.detail[0].msg as string;
    if (typeof b.message === 'string') return b.message;
    if (typeof b.reason === 'string') return b.reason;
  }
  if (status === 0) return 'Cannot reach the server. Is the API running?';
  return `Request failed (${status}).`;
}

export async function api<T>(
  path: string,
  init?: RequestInit & { json?: unknown },
): Promise<T> {
  const headers: Record<string, string> = {
    ...(init?.headers as Record<string, string> | undefined),
  };
  let body = init?.body;
  if (init?.json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(init.json);
  }
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers,
      body,
      cache: 'no-store',
    });
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Is the API running?');
  }
  if (!res.ok) {
    let parsed: unknown = null;
    try {
      parsed = await res.json();
    } catch {
      /* body not JSON */
    }
    throw new ApiError(res.status, messageFrom(res.status, parsed), parsed);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** GET with loading/error/data state + refresh. Errors are actionable. */
export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(path !== null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    if (path === null) return;
    try {
      const result = await api<T>(path);
      if (mounted.current) {
        setData(result);
        setError(null);
      }
    } catch (e) {
      if (mounted.current) setError(e as ApiError);
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    if (path === null) {
      setLoading(false);
      return;
    }
    setLoading(true);
    void refresh();
  }, [path, refresh]);

  return { data, error, loading, refresh, setData } as const;
}

/**
 * Poll a path while `isLive(data)` is true. Stops when data reaches a
 * terminal state, the tab is hidden, or the component unmounts. Network
 * errors do NOT stop polling (transient); the error surfaces once and the
 * next tick retries.
 */
export function usePolling<T>(
  path: string | null,
  isLive: (data: T) => boolean,
  intervalMs = 2000,
) {
  const { data, error, loading, refresh, setData } = useApi<T>(path);

  useEffect(() => {
    if (!path || data === null) return;
    if (!isLive(data)) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = () => {
      if (document.visibilityState === 'visible') void refresh();
      timer = setTimeout(tick, intervalMs);
    };
    timer = setTimeout(tick, intervalMs);
    return () => {
      if (timer) clearTimeout(timer);
    };
  }, [path, data, isLive, intervalMs, refresh]);

  return { data, error, loading, refresh, setData } as const;
}

/** Media URLs (video/thumbnail streams) for <video>/<img> src. */
export function mediaUrl(path: string): string {
  return `${API_URL}${path}`;
}

export function fmtDuration(s: number | null | undefined): string {
  if (s === null || s === undefined || Number.isNaN(s)) return '—';
  if (s < 60) return `${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  if (m < 60) return `${m}:${String(sec).padStart(2, '0')}`;
  return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}

export function fmtClock(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function fmtAgo(iso: string | null | undefined): string {
  if (!iso) return '—';
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '—';
  const s = Math.max(0, (Date.now() - then) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}
