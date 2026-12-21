'use client';

import { useState } from 'react';
import { api, fmtBytes } from '@/lib/api';
import {
  InlineConfirmButton,
  LightErrorState,
  LightLoading,
  LightSuccessBanner,
  SectionCard,
} from './ui';

export type StorageCategoryStats = {
  bytes: number;
  human_size: string;
  file_count: number;
};

export type StorageStats = {
  media_root: string;
  temp_dir: string;
  disk_total_bytes: number;
  disk_free_bytes: number;
  disk_total_human: string;
  disk_free_human: string;
  disk_used_pct: number;
  total_app_bytes: number;
  total_app_human: string;
  sources: StorageCategoryStats;
  renders: StorageCategoryStats;
  narration: StorageCategoryStats;
  analysis: StorageCategoryStats;
  temp_and_scratch: StorageCategoryStats;
  uploaded_reclaimable_bytes: number;
  uploaded_reclaimable_human: string;
  uploaded_shorts_count: number;
};

type StorageCleanResult = {
  freed_bytes: number;
  freed_human: string;
  files_removed: number;
  cleaned_temp_files: number;
  cleaned_uploaded_shorts: number;
};

export function StorageSection({
  stats,
  loading,
  error,
  onRefresh,
}: {
  stats: StorageStats | null;
  loading: boolean;
  error: { message: string } | null;
  onRefresh: () => void;
}) {
  const [cleaningTmp, setCleaningTmp] = useState(false);
  const [reclaimingUploads, setReclaimingUploads] = useState(false);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleClean(cleanTemp: boolean, cleanUploaded: boolean) {
    setActionMessage(null);
    setActionError(null);
    if (cleanTemp) setCleaningTmp(true);
    if (cleanUploaded) setReclaimingUploads(true);
    try {
      const res = await api<StorageCleanResult>('/storage/clean', {
        method: 'POST',
        json: { clean_temp: cleanTemp, clean_uploaded_shorts: cleanUploaded },
      });
      setActionMessage(
        `Cleanup completed: ${res.freed_human} reclaimed across ${res.files_removed} file(s).`,
      );
      onRefresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setCleaningTmp(false);
      setReclaimingUploads(false);
    }
  }

  const diskUsedBytes = stats
    ? Math.max(0, stats.disk_total_bytes - stats.disk_free_bytes)
    : 0;
  const diskPct = stats ? Math.min(100, Math.max(0, stats.disk_used_pct)) : 0;

  return (
    <SectionCard
      id="section-storage"
      title="Storage Management & Cleanup"
      subtitle="Monitor disk consumption by media category and safely reclaim space from published Shorts or scratch files."
      right={
        stats ? (
          <span className="rounded-full border border-slate-800 bg-slate-800 px-2.5 py-0.5 font-mono text-xs font-medium text-slate-300">
            {stats.total_app_human} app usage
          </span>
        ) : null
      }
    >
      {loading && stats === null ? (
        <LightLoading label="Loading storage statistics…" />
      ) : stats === null ? (
        <LightErrorState
          error={error ?? { message: 'Could not load storage stats.' }}
          onRetry={onRefresh}
        />
      ) : (
        <div className="space-y-5">
          {/* System disk bar */}
          <div className="rounded-xl border border-slate-800 bg-[#111722]/70 p-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="text-slate-300">
                <strong className="font-semibold text-slate-100">System disk:</strong>{' '}
                {fmtBytes(diskUsedBytes)} used ({diskPct.toFixed(1)}%) of{' '}
                {stats.disk_total_human}
              </span>
              <span className="font-mono font-medium text-slate-400">
                {stats.disk_free_human} free
              </span>
            </div>
            <div
              className="h-2.5 w-full overflow-hidden rounded-full bg-slate-800"
              role="progressbar"
              aria-valuenow={Math.round(diskPct)}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className={`h-full rounded-full transition-all duration-300 ${
                  diskPct > 90
                    ? 'bg-rose-500'
                    : diskPct > 75
                      ? 'bg-amber-500'
                      : 'bg-blue-600'
                }`}
                style={{ width: `${diskPct}%` }}
              />
            </div>
          </div>

          {/* Category breakdown */}
          <div className="space-y-2">
            <h3 className="m-0 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Application Storage ({stats.total_app_human} total)
            </h3>
            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full min-w-[480px] border-collapse text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    <th className="px-4 py-2.5">Category</th>
                    <th className="px-4 py-2.5">Files</th>
                    <th className="px-4 py-2.5 text-right">Size</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                  {[
                    {
                      label: 'Source videos (uploaded raw footage)',
                      stat: stats.sources,
                    },
                    {
                      label: 'Rendered shorts (generated .mp4 clips)',
                      stat: stats.renders,
                    },
                    {
                      label: 'Narration audio (TTS tracks)',
                      stat: stats.narration,
                    },
                    {
                      label: 'Analysis cache (transcripts, audio, vision)',
                      stat: stats.analysis,
                    },
                    {
                      label: 'Temporary & scratch files',
                      stat: stats.temp_and_scratch,
                    },
                  ].map((row) => (
                    <tr key={row.label} className="hover:bg-slate-800/40">
                      <td className="px-4 py-3 text-xs font-medium text-slate-200">
                        {row.label}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-400">
                        {row.stat.file_count}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs font-medium text-slate-100">
                        {row.stat.human_size}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Cleanup controls */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-[#111722]/70 p-4">
              <div>
                <h4 className="m-0 text-xs font-semibold text-slate-100">
                  Reclaimable disk space (published Shorts)
                </h4>
                <p className="m-0 mt-1 text-xs text-slate-400">
                  Shorts uploaded to YouTube no longer require local .mp4 files. Reclaiming keeps YouTube links, thumbnails, and metadata safe in your database.
                </p>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <span className="text-xs text-slate-300">
                  <strong className="font-semibold text-slate-100">
                    {stats.uploaded_reclaimable_human}
                  </strong>{' '}
                  across{' '}
                  <strong className="font-semibold text-slate-100">
                    {stats.uploaded_shorts_count}
                  </strong>{' '}
                  uploaded short(s)
                </span>
                <InlineConfirmButton
                  label={reclaimingUploads ? 'Reclaiming…' : 'Reclaim uploaded shorts'}
                  confirmLabel="Confirm reclaim"
                  busyLabel="Reclaiming…"
                  busy={reclaimingUploads}
                  disabled={stats.uploaded_shorts_count === 0}
                  onConfirm={() => handleClean(false, true)}
                />
              </div>
            </div>

            <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-[#111722]/70 p-4">
              <div>
                <h4 className="m-0 text-xs font-semibold text-slate-100">
                  Temporary processing &amp; scratch files
                </h4>
                <p className="m-0 mt-1 text-xs text-slate-400">
                  Remove intermediate render frames and temporary scratch artifacts that are no longer needed.
                </p>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <span className="text-xs text-slate-300">
                  <strong className="font-semibold text-slate-100">
                    {stats.temp_and_scratch.human_size}
                  </strong>{' '}
                  in{' '}
                  <strong className="font-semibold text-slate-100">
                    {stats.temp_and_scratch.file_count}
                  </strong>{' '}
                  file(s)
                </span>
                <InlineConfirmButton
                  variant="secondary"
                  label={cleaningTmp ? 'Cleaning…' : 'Clean scratch files'}
                  confirmLabel="Confirm clean"
                  busyLabel="Cleaning…"
                  busy={cleaningTmp}
                  disabled={stats.temp_and_scratch.file_count === 0}
                  onConfirm={() => handleClean(true, false)}
                />
              </div>
            </div>
          </div>

          <LightSuccessBanner message={actionMessage} />
          {actionError && <LightErrorState error={{ message: actionError }} />}
        </div>
      )}
    </SectionCard>
  );
}
