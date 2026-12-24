'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

const API_URL_STORAGE_KEY = 'ssf_api_url';
const AUTH_TOKEN_STORAGE_KEY = 'ssf_auth_token';
export const AUTH_CHANGED_EVENT = 'ssf-auth-changed';

export function getAuthToken(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    return window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setAuthToken(token: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
  } catch {
    /* ignore */
  }
}

export function clearAuthToken(): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
  } catch {
    /* ignore */
  }
}

export const DEFAULT_API_URL = (
  process.env.NEXT_PUBLIC_API_URL ?? 'http://127.0.0.1:8750'
).replace(/\/+$/, '');

export function normalizeApiUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null;
    }
    return `${parsed.origin}${parsed.pathname.replace(/\/+$/, '')}`;
  } catch {
    return null;
  }
}

function resolveInitialApiUrl(): string {
  if (typeof window === 'undefined') return DEFAULT_API_URL;
  try {
    const fromQuery = normalizeApiUrl(
      new URLSearchParams(window.location.search).get('api'),
    );
    if (fromQuery) {
      window.localStorage.setItem(API_URL_STORAGE_KEY, fromQuery);
      return fromQuery;
    }
    const fromStorage = normalizeApiUrl(
      window.localStorage.getItem(API_URL_STORAGE_KEY),
    );
    if (fromStorage) return fromStorage;
  } catch {
    /* ignore storage/URL errors in restricted contexts */
  }
  return DEFAULT_API_URL;
}

export const API_URL = resolveInitialApiUrl();

export function setApiUrlOverride(
  rawUrl: string,
): { ok: true; url: string } | { ok: false; error: string } {
  const normalized = normalizeApiUrl(rawUrl);
  if (!normalized) {
    return { ok: false, error: 'Enter a valid http:// or https:// URL.' };
  }
  try {
    window.localStorage.setItem(API_URL_STORAGE_KEY, normalized);
  } catch {
    return { ok: false, error: 'Could not save URL to browser storage.' };
  }
  return { ok: true, url: normalized };
}

export function clearApiUrlOverride(): void {
  try {
    window.localStorage.removeItem(API_URL_STORAGE_KEY);
  } catch {
    /* ignore */
  }
}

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
  const token = getAuthToken();
  if (token && !headers.Authorization && !headers.authorization) {
    headers.Authorization = `Bearer ${token}`;
  }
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
    if (res.status === 401 && !path.startsWith('/auth/login') && !path.startsWith('/auth/register')) {
      clearAuthToken();
    }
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

/**
 * Multipart upload with REAL byte-level progress (XHR — fetch cannot report
 * upload progress). `onProgress(sent, total)` fires only with bytes actually
 * transferred; total is the file size, so percentages are honest.
 */
export function uploadWithProgress(
  path: string,
  form: FormData,
  onProgress?: (sent: number, total: number) => void,
): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_URL}${path}`);
    const token = getAuthToken();
    if (token) {
      xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    }
    xhr.responseType = 'text';
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(e.loaded, e.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        let parsed: unknown = null;
        try {
          parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
        } catch {
          /* non-JSON body */
        }
        resolve(parsed);
        return;
      }
      let parsed: unknown = null;
      try {
        parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        /* non-JSON body */
      }
      reject(new ApiError(xhr.status, messageFrom(xhr.status, parsed), parsed));
    };
    xhr.onerror = () =>
      reject(new ApiError(0, 'Upload failed — cannot reach the server. Is the API running?'));
    xhr.onabort = () => reject(new ApiError(0, 'Upload cancelled.'));
    xhr.send(form);
  });
}

/** Map an upload/import failure to one honest, actionable sentence. */
export function uploadErrorMessage(e: unknown, maxBytes?: number | null): string {
  if (e instanceof ApiError) {
    if (e.status === 409) return e.message; // "already imported in this project…"
    if (e.status === 415) return 'That file is not a supported video format. Try .mp4, .mov, .mkv or .webm.';
    if (e.status === 0) return e.message;
    if (e.status === 400 && /too large/i.test(e.message)) {
      return maxBytes
        ? `That file is too large — uploads are limited to ${fmtBytes(maxBytes)}.`
        : e.message;
    }
    if (e.status === 404) return 'Project not found — it may have been deleted. Reload the page.';
    if (e.status >= 500) return 'The server failed while importing the video. Try again; if it keeps failing, check the server logs.';
    return e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

/** Human file size. */
export function fmtBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

/** Media URLs (video/thumbnail streams) for <video>/<img> src. */
export function mediaUrl(path: string): string {
  const base = `${API_URL}${path}`;
  const token = getAuthToken();
  if (!token) return base;
  const sep = base.includes('?') ? '&' : '?';
  return `${base}${sep}token=${encodeURIComponent(token)}`;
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
