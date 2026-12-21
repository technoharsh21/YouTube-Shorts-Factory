'use client';

import { useRef, useState } from 'react';
import { api, API_URL, fmtBytes, useApi } from '@/lib/api';
import {
  IconSpinner,
  IconUpload,
  InlineConfirmButton,
  LightErrorState,
  LightLoading,
  LightSuccessBanner,
  SectionCard,
  StatusBadge,
} from './ui';

type TransitionAsset = {
  id: string;
  name: string;
  category: 'action' | 'soft' | 'neutral';
  file_url: string;
  duration_s: number;
  width: number;
  height: number;
  file_size_bytes: number;
};

type TransitionLibrary = {
  enabled: boolean;
  intensity: string;
  builtins: Array<{ id: string; name: string }>;
  assets: TransitionAsset[];
};

export function TransitionsSection({ refreshSignal }: { refreshSignal?: number }) {
  const library = useApi<TransitionLibrary>(
    `/transitions${refreshSignal ? `?_r=${refreshSignal}` : ''}`,
  );
  const inputRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState('');
  const [category, setCategory] = useState<TransitionAsset['category']>('neutral');
  const [licensed, setLicensed] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const upload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file || !licensed) return;
    setUploading(true);
    setError(null);
    setMessage(null);
    try {
      const body = new FormData();
      body.append('file', file);
      body.append('name', name.trim() || file.name.replace(/\.[^.]+$/, ''));
      body.append('category', category);
      const response = await fetch(`${API_URL}/transitions/upload`, {
        method: 'POST',
        body,
      });
      if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.detail || 'Transition upload failed');
      }
      setMessage(`${file.name} added to the global transition library.`);
      setName('');
      void library.refresh();
    } catch (uploadError: unknown) {
      setError(
        uploadError instanceof Error ? uploadError.message : 'Transition upload failed',
      );
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  const remove = async (asset: TransitionAsset) => {
    setError(null);
    setMessage(null);
    try {
      await api(`/transitions/${asset.id}`, { method: 'DELETE' });
      setMessage(`${asset.name} deleted.`);
      void library.refresh();
    } catch (deleteError: unknown) {
      setError(deleteError instanceof Error ? deleteError.message : 'Delete failed');
    }
  };

  return (
    <SectionCard
      id="section-transitions"
      title="Motion-Aware Transitions"
      subtitle="Balanced mode uses scene purpose, local motion, and VLM action evidence to place transitions at meaningful cuts."
      right={
        library.data ? (
          <StatusBadge
            status={library.data.enabled ? 'ready' : 'unknown'}
            label={`Mode: ${library.data.intensity}`}
          />
        ) : null
      }
    >
      {library.loading && !library.data ? (
        <LightLoading label="Loading transition library…" />
      ) : library.error && !library.data ? (
        <LightErrorState error={library.error} onRetry={() => void library.refresh()} />
      ) : (
        <div className="space-y-5">
          {/* Built-in summary */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#111722] px-3.5 py-2.5 text-xs text-slate-400">
            <div>
              <span className="font-semibold text-slate-200">Built-in transitions:</span>{' '}
              {(library.data?.builtins ?? []).map((item) => item.name).join(', ') || 'None'}
            </div>
            <span className="text-[11px] text-slate-400">
              Pacing enhancement only; does not bypass Content ID
            </span>
          </div>

          {error && <LightErrorState error={{ message: error }} />}
          <LightSuccessBanner message={message} />

          {/* Upload form */}
          <div className="rounded-xl border border-slate-800 bg-[#111722]/70 p-4 space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:items-end">
              <div>
                <label
                  htmlFor="transition-display-name"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Display name
                </label>
                <input
                  id="transition-display-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={100}
                  placeholder="e.g. Glitch Swipe"
                  className="w-full rounded-lg border border-slate-800 bg-[#19212e] px-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor="transition-category"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Best for
                </label>
                <select
                  id="transition-category"
                  value={category}
                  onChange={(e) =>
                    setCategory(e.target.value as TransitionAsset['category'])
                  }
                  className="w-full rounded-lg border border-slate-800 bg-[#19212e] px-3 py-1.5 text-xs text-slate-100 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none"
                >
                  <option value="action">Action / high motion</option>
                  <option value="soft">Soft / emotional</option>
                  <option value="neutral">Neutral reveal</option>
                </select>
              </div>

              <div>
                <input
                  ref={inputRef}
                  type="file"
                  accept=".webm,.mov,video/webm,video/quicktime"
                  onChange={(e) => void upload(e)}
                  className="sr-only"
                />
                <button
                  type="button"
                  onClick={() => inputRef.current?.click()}
                  disabled={!licensed || uploading}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border-0 bg-blue-600 px-4 py-2 text-xs font-semibold text-white shadow-2xs transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-400"
                >
                  {uploading ? (
                    <>
                      <IconSpinner className="h-3.5 w-3.5 animate-spin" />
                      Uploading…
                    </>
                  ) : (
                    <>
                      <IconUpload className="h-3.5 w-3.5" />
                      Upload Transition
                    </>
                  )}
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={licensed}
                  onChange={(e) => setLicensed(e.target.checked)}
                  className="rounded border-slate-700 text-blue-400 focus:ring-blue-500"
                />
                <span>I own or have permission to use this transition asset.</span>
              </label>
              <span className="text-[11px] text-slate-400">
                Transparent WEBM or MOV · ≤ 3s · &lt; 50 MB
              </span>
            </div>
          </div>

          {/* Custom assets table */}
          {(library.data?.assets ?? []).length > 0 ? (
            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full min-w-[600px] border-collapse text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    <th className="px-4 py-2.5">Preview</th>
                    <th className="px-4 py-2.5">Name</th>
                    <th className="px-4 py-2.5">Category</th>
                    <th className="px-4 py-2.5">Details</th>
                    <th className="px-4 py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                  {library.data?.assets.map((asset) => (
                    <tr key={asset.id} className="hover:bg-slate-800/40">
                      <td className="px-4 py-3 align-middle">
                        <video
                          muted
                          loop
                          controls
                          width={96}
                          className="rounded border border-slate-800 bg-slate-900"
                          src={`${API_URL}${asset.file_url}`}
                        />
                      </td>
                      <td className="px-4 py-3 align-middle font-medium text-slate-100">
                        {asset.name}
                      </td>
                      <td className="px-4 py-3 align-middle">
                        <StatusBadge status="ready" label={asset.category} />
                      </td>
                      <td className="px-4 py-3 align-middle font-mono text-xs text-slate-400">
                        {asset.width}×{asset.height} · {asset.duration_s}s ·{' '}
                        {fmtBytes(asset.file_size_bytes)}
                      </td>
                      <td className="px-4 py-3 text-right align-middle">
                        <InlineConfirmButton
                          label="Delete"
                          confirmLabel="Confirm"
                          onConfirm={() => remove(asset)}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-slate-800 bg-[#111722]/70 px-4 py-6 text-center text-xs text-slate-400">
              No custom transition overlays uploaded. Built-in transitions remain active.
            </div>
          )}
        </div>
      )}
    </SectionCard>
  );
}
