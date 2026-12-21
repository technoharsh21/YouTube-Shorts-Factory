'use client';

import type { ReactNode } from 'react';
import {
  LightErrorState,
  LightLoading,
  SectionCard,
  StatusBadge,
} from './ui';

export type Health = {
  ok: boolean;
  version: string;
  schema_version: number;
  storage_writable: boolean;
  ffmpeg_available: boolean | null;
};

export type RenderSettings = {
  profile_name: string;
  profile_version: number;
  named_preset_selected: boolean;
  layout: string;
  canvas: string;
  fps: number;
  video_codec: string;
  audio_codec: string;
  crf: number;
  preset: string;
  encoder_policy: string;
  captions: boolean;
  audio_mix: { source_volume: number; narration_volume: number };
  safe_zones: Record<string, unknown>;
};

export type RenderProfile = {
  name: string;
  version: number;
  layout: string;
  caption_enabled: boolean;
  bottom_margin_px: number;
  top_margin_px: number;
  canvas_width: number;
  canvas_height: number;
  fps: number;
  crf: number;
  preset: string;
  encoder_policy: string;
  effective: boolean;
};

function fmt(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

function KvRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
      <dt className="text-xs font-medium text-slate-400">{label}</dt>
      <dd className="m-0 text-right text-xs text-slate-100">{value}</dd>
    </div>
  );
}

export function GeneralHealthCard({
  health,
  loading,
  error,
  onRetry,
}: {
  health: Health | null;
  loading: boolean;
  error: { message: string } | null;
  onRetry: () => void;
}) {
  return (
    <SectionCard
      id="section-system"
      title="General & System Health"
      subtitle="Runtime environment, database schema, and FFmpeg binary readiness"
    >
      {loading && health === null ? (
        <LightLoading />
      ) : health === null ? (
        <LightErrorState error={error ?? { message: 'No data.' }} onRetry={onRetry} />
      ) : (
        <div className="space-y-3">
          {error && <LightErrorState error={error} onRetry={onRetry} />}
          <dl className="m-0 divide-y divide-slate-800/70">
            <KvRow
              label="API healthy"
              value={
                <StatusBadge
                  status={health.ok ? 'healthy' : 'failed'}
                  label={health.ok ? 'Yes' : 'No'}
                />
              }
            />
            <KvRow
              label="Version"
              value={<code className="font-mono text-xs text-slate-200">{health.version}</code>}
            />
            <KvRow
              label="Schema version"
              value={<code className="font-mono text-xs text-slate-200">{health.schema_version}</code>}
            />
            <KvRow
              label="Storage writable"
              value={
                <StatusBadge
                  status={health.storage_writable ? 'ready' : 'failed'}
                  label={health.storage_writable ? 'Yes' : 'No'}
                />
              }
            />
            <KvRow
              label="FFmpeg available"
              value={
                health.ffmpeg_available === null ? (
                  <StatusBadge status="unknown" label="Unknown" />
                ) : (
                  <StatusBadge
                    status={health.ffmpeg_available ? 'ready' : 'missing'}
                    label={health.ffmpeg_available ? 'Yes' : 'No'}
                  />
                )
              }
            />
          </dl>
        </div>
      )}
    </SectionCard>
  );
}

export function EffectiveRenderCard({
  render,
  loading,
  error,
  onRetry,
}: {
  render: RenderSettings | null;
  loading: boolean;
  error: { message: string } | null;
  onRetry: () => void;
}) {
  return (
    <SectionCard
      id="section-rendering"
      title="Effective Render Settings (FFmpeg)"
      subtitle="Active encoding profile, canvas geometry, audio mix, and safe zones"
    >
      {loading && render === null ? (
        <LightLoading />
      ) : render === null ? (
        <LightErrorState error={error ?? { message: 'No data.' }} onRetry={onRetry} />
      ) : (
        <div className="space-y-4">
          {error && <LightErrorState error={error} onRetry={onRetry} />}

          <dl className="m-0 divide-y divide-slate-800/70">
            <KvRow
              label="Profile"
              value={
                <code className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-200">
                  {render.profile_name} · v{render.profile_version}
                  {render.named_preset_selected ? '' : ' (derived)'}
                </code>
              }
            />
            <KvRow label="Layout" value={<span className="font-medium">{render.layout}</span>} />
            <KvRow
              label="Canvas & FPS"
              value={
                <code className="font-mono text-xs text-slate-200">
                  {render.canvas} @ {render.fps} fps
                </code>
              }
            />
            <KvRow
              label="Codecs"
              value={
                <code className="font-mono text-xs text-slate-200">
                  {render.video_codec} / {render.audio_codec}
                </code>
              }
            />
            <KvRow
              label="CRF & Preset"
              value={
                <code className="font-mono text-xs text-slate-200">
                  CRF {render.crf} · {render.preset}
                </code>
              }
            />
            <KvRow label="Encoder policy" value={<span>{render.encoder_policy}</span>} />
            <KvRow
              label="Captions"
              value={
                <StatusBadge
                  status={render.captions ? 'ready' : 'unknown'}
                  label={render.captions ? 'Enabled' : 'Disabled'}
                />
              }
            />
            <KvRow
              label="Audio mix"
              value={
                <code className="font-mono text-xs text-slate-200">
                  source {render.audio_mix.source_volume} · narration{' '}
                  {render.audio_mix.narration_volume}
                </code>
              }
            />
            {Object.entries(render.safe_zones).map(([k, v]) => (
              <KvRow
                key={k}
                label={`Safe zone · ${k}`}
                value={<code className="font-mono text-xs text-slate-300">{fmt(v)}</code>}
              />
            ))}
          </dl>
        </div>
      )}
    </SectionCard>
  );
}

export function RenderPresetsSection({
  profiles,
  loading,
  error,
  onRetry,
}: {
  profiles: RenderProfile[] | null;
  loading: boolean;
  error: { message: string } | null;
  onRetry: () => void;
}) {
  return (
    <SectionCard
      id="section-presets"
      title="Render & Audio Presets"
      subtitle="Configured output profiles with layout, captioning, canvas, and encoder parameters"
    >
      {loading && profiles === null ? (
        <LightLoading label="Loading render presets…" />
      ) : profiles === null ? (
        <LightErrorState error={error ?? { message: 'No data.' }} onRetry={onRetry} />
      ) : (
        <div className="space-y-3">
          {error && <LightErrorState error={error} onRetry={onRetry} />}
          <div className="overflow-x-auto rounded-lg border border-slate-800">
            <table className="w-full min-w-[700px] border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  <th className="px-4 py-2.5">Name</th>
                  <th className="px-4 py-2.5">Version</th>
                  <th className="px-4 py-2.5">Layout</th>
                  <th className="px-4 py-2.5">Captions</th>
                  <th className="px-4 py-2.5">Canvas</th>
                  <th className="px-4 py-2.5">Encoder policy</th>
                  <th className="px-4 py-2.5">CRF / preset</th>
                  <th className="px-4 py-2.5 text-right">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                {profiles.map((p) => (
                  <tr key={p.name} className="hover:bg-slate-800/40">
                    <td className="px-4 py-3 font-medium text-slate-100">{p.name}</td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-400">v{p.version}</td>
                    <td className="px-4 py-3 text-xs text-slate-300">{p.layout}</td>
                    <td className="px-4 py-3">
                      <StatusBadge
                        status={p.caption_enabled ? 'ready' : 'unknown'}
                        label={p.caption_enabled ? 'On' : 'Off'}
                      />
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-300">
                      {p.canvas_width}×{p.canvas_height} @ {p.fps}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">{p.encoder_policy}</td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-300">
                      {p.crf} / {p.preset}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {p.effective ? (
                        <StatusBadge status="ready" label="Effective" />
                      ) : (
                        <span className="text-xs text-slate-400">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </SectionCard>
  );
}
