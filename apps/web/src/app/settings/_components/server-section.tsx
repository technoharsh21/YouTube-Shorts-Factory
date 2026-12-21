'use client';

import { useState } from 'react';
import {
  API_URL,
  clearApiUrlOverride,
  DEFAULT_API_URL,
  setApiUrlOverride,
} from '@/lib/api';
import { SectionCard, StatusBadge } from './ui';

export function BackendServerSection() {
  const [input, setInput] = useState(API_URL);
  const [error, setError] = useState<string | null>(null);
  const isOverridden = API_URL !== DEFAULT_API_URL;

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    const res = setApiUrlOverride(input);
    if (!res.ok) {
      setError(res.error);
      return;
    }
    setError(null);
    window.location.reload();
  };

  const handleReset = () => {
    clearApiUrlOverride();
    window.location.reload();
  };

  return (
    <SectionCard
      id="section-server"
      title="Backend Server URL"
      subtitle="Point this interface to your active local PC tunnel or API endpoint without redeploying."
      right={
        <StatusBadge
          status={isOverridden ? 'warning' : 'ready'}
          label={isOverridden ? 'Custom Override' : 'Default Endpoint'}
        />
      }
    >
      <div className="space-y-3">
        <form onSubmit={handleSave} className="flex flex-wrap items-center gap-2.5">
          <div className="min-w-[240px] flex-1">
            <label htmlFor="backend-server-url" className="sr-only">
              Backend Server URL
            </label>
            <input
              id="backend-server-url"
              type="url"
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                if (error) setError(null);
              }}
              placeholder="https://your-tunnel.trycloudflare.com"
              required
              className="w-full rounded-lg border border-slate-800 bg-[#19212e] px-3.5 py-2 font-mono text-xs text-slate-100 placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            className="inline-flex items-center rounded-lg border-0 bg-blue-600 px-4 py-2 text-xs font-semibold text-white shadow-2xs transition hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
          >
            Save &amp; Reconnect
          </button>
          {isOverridden && (
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center rounded-lg border border-slate-800 bg-[#19212e] px-3.5 py-2 text-xs font-medium text-slate-300 transition hover:border-slate-700 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-blue-600"
            >
              Reset to Default
            </button>
          )}
        </form>

        {error && (
          <p role="alert" className="m-0 text-xs text-rose-400">
            {error}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-[#111722] px-3.5 py-2.5 text-xs text-slate-400">
          <div>
            <span className="font-medium text-slate-300">Active endpoint:</span>{' '}
            <code className="rounded bg-[#19212e] px-1.5 py-0.5 font-mono text-slate-100 border border-slate-800">
              {API_URL}
            </code>
            {isOverridden && (
              <span className="ml-2 text-slate-400">
                (default: <code className="font-mono text-slate-300">{DEFAULT_API_URL}</code>)
              </span>
            )}
          </div>
          <span className="text-[11px] text-slate-400">
            Tip: append <code className="font-mono text-slate-300">?api=https://…</code> to any link
          </span>
        </div>
      </div>
    </SectionCard>
  );
}
