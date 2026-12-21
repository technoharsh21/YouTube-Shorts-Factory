'use client';

import { useEffect, useRef, useState } from 'react';
import { api, API_URL, fmtBytes, useApi } from '@/lib/api';
import { WatermarkPositioner, type WatermarkCoords } from '@/components/watermark-positioner';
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

type BrandingStatus = {
  exists: boolean;
  filename: string;
  path: string;
  url: string | null;
  channel_name: string;
  size_bytes: number;
  default_opacity: number;
  default_x: number;
  default_y: number;
  default_w: number;
};

export function BrandingSection({ refreshSignal }: { refreshSignal?: number }) {
  const { data: branding, error, loading, refresh } = useApi<BrandingStatus>(
    `/branding/logo${refreshSignal ? `?_r=${refreshSignal}` : ''}`,
  );
  const [uploading, setUploading] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [coords, setCoords] = useState<WatermarkCoords>({
    x: 12,
    y: 663,
    w: 140,
    opacity: 0.6,
  });
  const [savingDefault, setSavingDefault] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (branding) {
      setCoords({
        x: branding.default_x ?? 12,
        y: branding.default_y ?? 663,
        w: branding.default_w ?? 140,
        opacity: branding.default_opacity ?? 0.6,
      });
    }
  }, [
    branding?.default_x,
    branding?.default_y,
    branding?.default_w,
    branding?.default_opacity,
  ]);

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setActionError(null);
    setSuccessMsg(null);
    try {
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch(`${API_URL}/branding/logo`, {
        method: 'POST',
        body: formData,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Upload failed');
      }
      setSuccessMsg(`Uploaded ${file.name} successfully.`);
      void refresh();
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleResetDefault = async () => {
    setActionError(null);
    setSuccessMsg(null);
    try {
      await api('/branding/logo/reset-default', { method: 'POST' });
      setSuccessMsg('Generated default channel logo badge.');
      void refresh();
    } catch (err: unknown) {
      setActionError(
        err instanceof Error ? err.message : 'Failed to generate default badge',
      );
    }
  };

  const handleDelete = async () => {
    setActionError(null);
    setSuccessMsg(null);
    try {
      await api('/branding/logo', { method: 'DELETE' });
      setSuccessMsg('Branding logo deleted.');
      void refresh();
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : 'Delete failed');
    }
  };

  const handleSaveDefault = async () => {
    setSavingDefault(true);
    setSaveSuccess(false);
    setActionError(null);
    try {
      await api('/branding/logo/position', {
        method: 'POST',
        json: {
          x: coords.x,
          y: coords.y,
          w: coords.w,
          opacity: coords.opacity,
        },
      });
      setSaveSuccess(true);
      setSuccessMsg(
        `Default watermark placement saved (x=${coords.x}, y=${coords.y}, w=${coords.w}px, opacity=${Math.round(
          coords.opacity * 100,
        )}%).`,
      );
      void refresh();
      setTimeout(() => setSaveSuccess(false), 3000);
    } catch (err: unknown) {
      setActionError(
        err instanceof Error ? err.message : 'Failed to save default placement',
      );
    } finally {
      setSavingDefault(false);
    }
  };

  const channelName = branding?.channel_name || 'Harsh Gaming';

  return (
    <SectionCard
      id="section-branding"
      title={`Channel Branding & Watermark (${channelName})`}
      subtitle="Burn your channel logo watermark onto rendered Shorts and thumbnails for consistent brand identity."
      right={
        branding ? (
          <StatusBadge
            status={branding.exists ? 'ready' : 'unknown'}
            label={branding.exists ? `Active · ${fmtBytes(branding.size_bytes)}` : 'No Logo Uploaded'}
          />
        ) : null
      }
    >
      {loading && !branding ? (
        <LightLoading label="Loading branding configuration…" />
      ) : error && !branding ? (
        <LightErrorState error={error} onRetry={() => void refresh()} />
      ) : (
        <div className="space-y-5">
          {actionError && <LightErrorState error={{ message: actionError }} />}
          <LightSuccessBanner message={successMsg} />

          {/* C. Interactive Watermark Editor */}
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-slate-100 shadow-inner">
            <WatermarkPositioner
              logoUrl={branding?.exists ? `${API_URL}/branding/logo/file?t=${Date.now()}` : undefined}
              channelName={channelName}
              coords={coords}
              onChange={setCoords}
              onSaveDefault={handleSaveDefault}
              savingDefault={savingDefault}
              saveSuccess={saveSuccess}
            />
          </div>

          {/* D. Logo Asset Management */}
          <div
            id="section-logo-assets"
            className="rounded-xl border border-slate-800 bg-[#111722]/70 p-4 sm:p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
              <div>
                <h3 className="m-0 text-sm font-semibold text-slate-100">
                  Logo Asset Management
                </h3>
                <p className="m-0 mt-0.5 text-xs text-slate-400">
                  Transparent PNG recommended. Drag the watermark above and click &ldquo;Save as Channel Default&rdquo;.
                </p>
              </div>
              {branding?.exists && (
                <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-[#19212e] px-2.5 py-1.5">
                  <img
                    src={`${API_URL}/branding/logo/file?t=${branding.size_bytes}`}
                    alt={`${channelName} logo preview`}
                    className="h-7 w-7 rounded object-contain bg-slate-900 p-0.5"
                  />
                  <span className="font-mono text-[11px] text-slate-400">
                    {branding.filename || 'logo.png'}
                  </span>
                </div>
              )}
            </div>

            <dl className="m-0 my-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-lg border border-slate-800 bg-[#19212e] p-3">
                <dt className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Channel Name
                </dt>
                <dd className="m-0 mt-1 text-sm font-semibold text-slate-100">
                  {channelName}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-[#19212e] p-3">
                <dt className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Logo File
                </dt>
                <dd className="m-0 mt-1 truncate font-mono text-xs text-slate-200" title={branding?.path || 'storage/branding/logo.png'}>
                  {branding?.path || 'storage/branding/logo.png'}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-[#19212e] p-3">
                <dt className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Asset Status
                </dt>
                <dd className="m-0 mt-1">
                  {branding?.exists ? (
                    <StatusBadge status="ready" label={`Active (${fmtBytes(branding.size_bytes)})`} />
                  ) : (
                    <StatusBadge status="unknown" label="Not Found" />
                  )}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-[#19212e] p-3">
                <dt className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Default Geometry
                </dt>
                <dd className="m-0 mt-1 font-mono text-xs text-slate-200">
                  x={branding?.default_x ?? 60}, y={branding?.default_y ?? 130}, w={branding?.default_w ?? 140}px, {Math.round((branding?.default_opacity ?? 0.6) * 100)}%
                </dd>
              </div>
            </dl>

            <div className="flex flex-wrap items-center gap-2.5">
              <input
                ref={fileInputRef}
                type="file"
                accept=".png,.jpg,.jpeg,.webp"
                onChange={handleUpload}
                className="sr-only"
                id="branding-logo-file-input"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading}
                className="inline-flex items-center gap-1.5 rounded-lg border-0 bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white shadow-2xs transition hover:bg-blue-700 disabled:opacity-50"
              >
                {uploading ? (
                  <>
                    <IconSpinner className="h-3.5 w-3.5 animate-spin" />
                    Uploading…
                  </>
                ) : (
                  <>
                    <IconUpload className="h-3.5 w-3.5" />
                    {branding?.exists ? 'Upload / Replace Logo' : 'Upload Logo'}
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={() => void handleResetDefault()}
                disabled={uploading}
                className="inline-flex items-center rounded-lg border border-slate-800 bg-[#19212e] px-3.5 py-2 text-xs font-medium text-slate-300 transition hover:border-slate-700 hover:bg-slate-800 disabled:opacity-50"
              >
                Generate Starter Badge
              </button>

              {branding?.exists && (
                <InlineConfirmButton
                  label="Delete Logo"
                  confirmLabel="Confirm delete"
                  busy={uploading}
                  onConfirm={handleDelete}
                />
              )}
            </div>
          </div>
        </div>
      )}
    </SectionCard>
  );
}
