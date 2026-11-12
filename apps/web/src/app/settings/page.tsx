'use client';

import { useState, useRef, useEffect, type ReactNode } from 'react';
import { api, API_URL, fmtBytes, useApi } from '@/lib/api';
import { WatermarkPositioner, type WatermarkCoords } from '@/components/watermark-positioner';
import {
  ActionButton,
  Badge,
  Card,
  ErrorState,
  KV,
  Loading,
  PageHeader,
  ProgressBar,
} from '@/components/ui';

/* ── live endpoint shapes ───────────────────────────────────────────────── */

type Health = {
  ok: boolean;
  version: string;
  schema_version: number;
  storage_writable: boolean;
  ffmpeg_available: boolean | null;
};

type StorageCategoryStats = {
  bytes: number;
  human_size: string;
  file_count: number;
};

type StorageStats = {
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

type RenderSettings = {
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

type RenderProfile = {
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

/* ── static config defaults (verbatim from backend config.py) ──────────── */
/* Secret-bearing fields (ai_api_key, vlm_api_key, openshorts_api_key,
 * yt_client_secret, yt_token_key) are intentionally NOT listed here and
 * must never be displayed anywhere. */

type ConfigRow = { field: string; value: string; note?: string };

const envOf = (field: string) => `SSF_${field.toUpperCase()}`;

const AI_ROWS: ConfigRow[] = [
  { field: 'ai_provider', value: 'none', note: 'none | mock | qwen | gemini | ollama | openai-compatible' },
  { field: 'ai_model', value: '(empty)' },
  { field: 'ai_base_url', value: '(empty)' },
  { field: 'ai_max_retries', value: '2', note: 'bounded retries when AI output fails validation' },
  { field: 'ai_eval_batch_size', value: '8', note: 'max candidates per evaluation call' },
  { field: 'ai_fallback_enabled', value: 'true', note: 'deterministic fallback chains when the primary provider fails' },
  { field: 'ai_retry_backoff_base', value: '1.0', note: '1.0 = no backoff, 2.0 = exponential' },
  { field: 'ai_evaluation_provider', value: '(empty)', note: 'empty = default routing' },
  { field: 'ai_evaluation_model', value: '(empty)' },
  { field: 'ai_narration_provider', value: '(empty)' },
  { field: 'ai_narration_model', value: '(empty)' },
  { field: 'ai_vision_provider', value: '(empty)' },
  { field: 'ai_vision_model', value: '(empty)' },
  { field: 'ai_requirement_provider', value: '(empty)' },
  { field: 'ai_requirement_model', value: '(empty)' },
  { field: 'ai_provider_priorities', value: '(empty)', note: 'format: "provider:priority,provider:priority"' },
];

const CAPTION_ROWS: ConfigRow[] = [
  { field: 'captions_enabled', value: 'false', note: 'with false the render path is byte-identical to a captions-free render' },
  { field: 'caption_source', value: 'narration', note: 'narration | source — never mixed in one document' },
  { field: 'caption_language', value: '(empty)', note: 'BCP-47 tag; empty means "en"' },
  { field: 'caption_max_words', value: '6' },
  { field: 'caption_max_chars', value: '42' },
  { field: 'caption_max_duration_s', value: '2.5' },
  { field: 'caption_min_duration_s', value: '0.8' },
  { field: 'caption_max_lines', value: '2' },
  { field: 'caption_silence_gap_s', value: '0.6' },
  { field: 'caption_line_chars', value: '20' },
  { field: 'caption_font', value: 'DejaVu Sans' },
  { field: 'caption_font_dir', value: '(empty)', note: 'optional directory of .ttf/.otf fonts' },
  { field: 'caption_font_size', value: '64' },
  { field: 'caption_primary_color', value: '#FFFFFF' },
  { field: 'caption_outline_color', value: '#000000' },
  { field: 'caption_outline_width', value: '4' },
  { field: 'caption_shadow', value: 'true' },
  { field: 'caption_background', value: 'false' },
  { field: 'caption_position', value: 'lower-middle', note: 'lower-middle | lower-third' },
  { field: 'caption_margin_left', value: '96 px' },
  { field: 'caption_margin_right', value: '96 px' },
  { field: 'caption_margin_top', value: '144 px' },
  { field: 'caption_margin_bottom', value: '480 px', note: 'YouTube-safe bottom area on the 1080×1920 reference' },
  { field: 'caption_max_width_ratio', value: '0.9' },
  { field: 'caption_char_width_factor', value: '0.62', note: 'bold-glyph width heuristic for safe-area validation' },
  { field: 'caption_line_height_factor', value: '1.35' },
];

const VISION_ROWS: ConfigRow[] = [
  { field: 'vision_enabled', value: 'false', note: 'with false the pipeline is bit-identical to the vision-free render' },
  { field: 'vision_detector', value: 'none', note: 'none | basic (motion) | haar (motion + face/person presence)' },
  { field: 'vision_sample_fps', value: '1.0' },
  { field: 'vision_max_frames', value: '120' },
  { field: 'vision_frame_width', value: '640', note: 'frames downscaled to this width before detection' },
  { field: 'vision_jpeg_quality', value: '4', note: 'FFmpeg -q:v; lower = better' },
  { field: 'vision_min_confidence', value: '0.5' },
  { field: 'vision_track_iou_threshold', value: '0.3' },
  { field: 'vision_track_max_gap_s', value: '3.0' },
  { field: 'vision_motion_norm', value: '0.10' },
  { field: 'vision_weight_subject_presence', value: '0.30' },
  { field: 'vision_weight_subject_size', value: '0.20' },
  { field: 'vision_weight_motion', value: '0.20' },
  { field: 'vision_weight_face', value: '0.10' },
  { field: 'vision_weight_framing', value: '0.20' },
  { field: 'reframing_max_center_velocity', value: '0.25', note: 'max crop-center travel per second (fraction of frame)' },
  { field: 'reframing_ema_alpha', value: '0.6' },
  { field: 'reframing_min_track_frames', value: '2' },
];

const VLM_ROWS: ConfigRow[] = [
  { field: 'vlm_enabled', value: 'false', note: 'optional VLM semantic understanding (Phase 12)' },
  { field: 'vlm_provider', value: 'mock', note: 'mock | openai-compatible | gemini' },
  { field: 'vlm_model', value: '(empty)' },
  { field: 'vlm_base_url', value: '(empty)' },
  { field: 'vlm_max_frames', value: '10', note: 'frames per VLM call (context-overflow bound)' },
  { field: 'vlm_interval_s', value: '8.0', note: 'seconds between frame samples' },
  { field: 'vlm_max_image_width', value: '1024' },
  { field: 'vlm_image_quality', value: '2', note: 'JPEG quality; 2 ≈ near-lossless' },
  { field: 'vlm_max_image_bytes', value: '2097152' },
  { field: 'vlm_max_total_frame_bytes', value: '20971520' },
  { field: 'vlm_max_retries', value: '2' },
  { field: 'vlm_timeout_s', value: '300.0' },
  { field: 'vlm_batch_size', value: '8' },
  { field: 'vlm_prefer_semantic_diversity', value: 'false' },
  { field: 'vlm_semantic_diversity_bonus', value: '0.05' },
  { field: 'vlm_semantic_redundancy_penalty', value: '0.05' },
];

/* ── value formatting ──────────────────────────────────────────────────── */

function fmt(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/* ── small building blocks ─────────────────────────────────────────────── */

function LiveCard<T>({
  title,
  loading,
  error,
  data,
  onRetry,
  children,
}: {
  title: string;
  loading: boolean;
  error: { message: string } | null;
  data: T | null;
  onRetry: () => void;
  children: (data: T) => ReactNode;
}) {
  if (loading && data === null) {
    return (
      <Card title={title}>
        <Loading />
      </Card>
    );
  }
  if (data === null) {
    return (
      <Card title={title}>
        <ErrorState error={error ?? { message: 'No data.' }} onRetry={onRetry} />
      </Card>
    );
  }
  if (error) {
    // Stale data with a refresh error — show data, note the error.
    return (
      <Card title={title}>
        <ErrorState error={error} onRetry={onRetry} />
        {children(data)}
      </Card>
    );
  }
  return <Card title={title}>{children(data)}</Card>;
}

function StaticConfigCard({
  title,
  rows,
  intro,
}: {
  title: string;
  rows: ConfigRow[];
  intro?: ReactNode;
}) {
  return (
    <Card title={title}>
      <p className="muted" style={{ marginTop: 0, fontSize: 12 }}>
        Config file values (env: SSF_*) — code defaults from{' '}
        <span className="mono">config.py</span>. The live effective value may
        differ when overridden via environment variables or{' '}
        <span className="mono">.env</span>. Secret-bearing settings are never
        shown here or by any endpoint.
      </p>
      {intro ? <p style={{ fontSize: 13 }}>{intro}</p> : null}
      <table>
        <thead>
          <tr>
            <th>Setting</th>
            <th>Env var</th>
            <th>Default</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.field}>
              <td>
                {r.field.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase())}
                {r.note ? (
                  <div className="muted" style={{ fontSize: 11 }}>{r.note}</div>
                ) : null}
              </td>
              <td className="mono muted">{envOf(r.field)}</td>
              <td className="mono">{r.value}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function StorageManagerCard({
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
        `Cleanup completed: ${res.freed_human} reclaimed across ${res.files_removed} file(s)`
      );
      onRefresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setCleaningTmp(false);
      setReclaimingUploads(false);
    }
  }

  if (loading && stats === null) {
    return (
      <Card title="Storage management & cleanup">
        <Loading />
      </Card>
    );
  }

  if (stats === null) {
    return (
      <Card title="Storage management & cleanup">
        <ErrorState error={error ?? { message: 'Could not load storage stats.' }} onRetry={onRefresh} />
      </Card>
    );
  }

  const diskUsedBytes = Math.max(0, stats.disk_total_bytes - stats.disk_free_bytes);
  const diskFraction = stats.disk_used_pct > 0 ? stats.disk_used_pct / 100 : 0;

  return (
    <Card title="Storage management & cleanup">
      <div style={{ marginBottom: 16 }}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            fontSize: 13,
            marginBottom: 6,
          }}
        >
          <span>
            <strong>System disk:</strong> {fmtBytes(diskUsedBytes)} used ({stats.disk_used_pct.toFixed(1)}%) of{' '}
            {stats.disk_total_human}
          </span>
          <span className="muted">{stats.disk_free_human} free</span>
        </div>
        <ProgressBar fraction={diskFraction} />
      </div>

      <div style={{ marginBottom: 16 }}>
        <h3 style={{ fontSize: 14, margin: '0 0 8px' }}>
          Application storage ({stats.total_app_human} total)
        </h3>
        <table>
          <thead>
            <tr>
              <th>Category</th>
              <th>Files</th>
              <th>Size</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Source videos (uploaded raw footage)</td>
              <td className="mono">{stats.sources.file_count}</td>
              <td className="mono">{stats.sources.human_size}</td>
            </tr>
            <tr>
              <td>Rendered shorts (generated .mp4 clips)</td>
              <td className="mono">{stats.renders.file_count}</td>
              <td className="mono">{stats.renders.human_size}</td>
            </tr>
            <tr>
              <td>Narration audio (TTS tracks)</td>
              <td className="mono">{stats.narration.file_count}</td>
              <td className="mono">{stats.narration.human_size}</td>
            </tr>
            <tr>
              <td>Analysis cache (transcripts, audio, vision)</td>
              <td className="mono">{stats.analysis.file_count}</td>
              <td className="mono">{stats.analysis.human_size}</td>
            </tr>
            <tr>
              <td>Temporary & scratch files</td>
              <td className="mono">{stats.temp_and_scratch.file_count}</td>
              <td className="mono">{stats.temp_and_scratch.human_size}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div
        style={{
          background: 'var(--surface-2, rgba(255,255,255,0.03))',
          padding: '12px 14px',
          borderRadius: 6,
          marginBottom: 16,
          border: '1px solid var(--border)',
        }}
      >
        <h4 style={{ fontSize: 13, margin: '0 0 6px' }}>Reclaimable disk space</h4>
        <p className="muted" style={{ fontSize: 12, margin: '0 0 10px' }}>
          Shorts safely uploaded and published to YouTube no longer require local .mp4 video files.
          Reclaiming deletes the local video files while keeping YouTube links, thumbnails, and channel metadata safe in your database.
        </p>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 10,
          }}
        >
          <span style={{ fontSize: 13 }}>
            <strong>{stats.uploaded_reclaimable_human}</strong> reclaimable across{' '}
            <strong>{stats.uploaded_shorts_count}</strong> uploaded short(s)
          </span>
          <ActionButton
            onClick={() => void handleClean(false, true)}
            disabled={reclaimingUploads || stats.uploaded_shorts_count === 0}
            title={
              stats.uploaded_shorts_count === 0
                ? 'No uploaded shorts eligible to reclaim.'
                : 'Delete local MP4s of published shorts'
            }
          >
            {reclaimingUploads ? 'Reclaiming…' : 'Reclaim uploaded shorts'}
          </ActionButton>
        </div>
      </div>

      <div className="btn-row" style={{ alignItems: 'center' }}>
        <ActionButton
          className="secondary"
          onClick={() => void handleClean(true, false)}
          disabled={cleaningTmp || stats.temp_and_scratch.file_count === 0}
          title={
            stats.temp_and_scratch.file_count === 0
              ? 'No temporary files to clean.'
              : 'Clean temporary processing scratch files'
          }
        >
          {cleaningTmp ? 'Cleaning…' : 'Clean temporary scratch files'}
        </ActionButton>
      </div>

      {actionMessage ? (
        <div
          style={{
            marginTop: 12,
            padding: '8px 12px',
            background: 'rgba(34,197,94,0.1)',
            color: '#22c55e',
            borderRadius: 4,
            fontSize: 12,
          }}
        >
          ✓ {actionMessage}
        </div>
      ) : null}
      {actionError ? (
        <div style={{ marginTop: 12 }}>
          <ErrorState error={{ message: actionError }} />
        </div>
      ) : null}
    </Card>
  );
}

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

function ChannelBrandingCard() {
  const { data: branding, error, loading, refresh } = useApi<BrandingStatus>('/branding/logo');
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
  }, [branding?.default_x, branding?.default_y, branding?.default_w, branding?.default_opacity]);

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
      setActionError(err instanceof Error ? err.message : 'Failed to generate default badge');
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
          coords.opacity * 100
        )}%).`
      );
      void refresh();
      setTimeout(() => setSaveSuccess(false), 3000);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : 'Failed to save default placement');
    } finally {
      setSavingDefault(false);
    }
  };

  return (
    <Card title={`Channel Branding & Watermark (${branding?.channel_name || 'Harsh Gaming'})`}>
      <p className="muted" style={{ fontSize: 13, marginTop: 0 }}>
        Burn your channel logo watermark onto rendered Shorts and thumbnails to establish a consistent brand identity.
      </p>

      {actionError && (
        <div style={{ marginBottom: 12 }}>
          <ErrorState error={{ message: actionError }} />
        </div>
      )}
      {successMsg && (
        <div
          style={{
            marginBottom: 12,
            padding: '8px 12px',
            background: 'rgba(34,197,94,0.1)',
            color: '#22c55e',
            borderRadius: 4,
            fontSize: 12,
          }}
        >
          ✓ {successMsg}
        </div>
      )}

      {/* Interactive Watermark Positioner */}
      <div style={{ marginBottom: 20 }}>
        <WatermarkPositioner
          logoUrl={branding?.exists ? `${API_URL}/branding/logo/file?t=${Date.now()}` : undefined}
          channelName={branding?.channel_name || 'Harsh Gaming'}
          coords={coords}
          onChange={setCoords}
          onSaveDefault={handleSaveDefault}
          savingDefault={savingDefault}
          saveSuccess={saveSuccess}
        />
      </div>

      {/* Logo File Details & Controls */}
      <div
        style={{
          background: 'var(--surface-2, rgba(255,255,255,0.03))',
          borderRadius: 8,
          border: '1px solid var(--border)',
          padding: 16,
        }}
      >
        <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 10, color: 'var(--foreground)' }}>
          Logo Asset Management
        </div>
        <table style={{ marginBottom: 16 }}>
          <tbody>
            <tr>
              <td style={{ width: 140 }}>Channel Name</td>
              <td><strong>{branding?.channel_name || 'Harsh Gaming'}</strong></td>
            </tr>
            <tr>
              <td>Logo File</td>
              <td className="mono">{branding?.path || 'storage/branding/logo.png'}</td>
            </tr>
            <tr>
              <td>Status</td>
              <td>
                {branding?.exists ? (
                  <Badge status="READY" label={`Active (${fmtBytes(branding.size_bytes)})`} />
                ) : (
                  <Badge status="IDLE" label="Not Found" />
                )}
              </td>
            </tr>
            <tr>
              <td>Default Geometry</td>
              <td className="mono">
                x={branding?.default_x ?? 60}, y={branding?.default_y ?? 130}, width={branding?.default_w ?? 140}px, opacity={Math.round((branding?.default_opacity ?? 0.6) * 100)}%
              </td>
            </tr>
          </tbody>
        </table>

        <div className="btn-row" style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <input
            ref={fileInputRef}
            type="file"
            accept=".png,.jpg,.jpeg,.webp"
            onChange={handleUpload}
            style={{ display: 'none' }}
            id="branding-logo-file-input"
          />
          <ActionButton
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
          >
            {uploading ? 'Uploading...' : branding?.exists ? 'Upload / Replace Logo' : 'Upload Logo'}
          </ActionButton>

          <ActionButton
            variant="secondary"
            onClick={handleResetDefault}
            disabled={uploading}
          >
            Generate Starter Badge
          </ActionButton>

          {branding?.exists && (
            <ActionButton
              variant="danger"
              onClick={handleDelete}
              disabled={uploading}
            >
              Delete Logo
            </ActionButton>
          )}
        </div>
        <p className="hint" style={{ marginTop: 10, fontSize: 11, marginBottom: 0 }}>
          Place your logo directly in <code>storage/branding/logo.png</code> or use the upload button above.
          Transparent PNG is recommended. Drag the watermark above to your preferred spot and click &quot;Save as Channel Default&quot;.
        </p>
      </div>
    </Card>
  );
}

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

function TransitionLibraryCard() {
  const library = useApi<TransitionLibrary>('/transitions');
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
      const response = await fetch(`${API_URL}/transitions/upload`, { method: 'POST', body });
      if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.detail || 'Transition upload failed');
      }
      setMessage(`${file.name} added to the global transition library.`);
      setName('');
      void library.refresh();
    } catch (uploadError: unknown) {
      setError(uploadError instanceof Error ? uploadError.message : 'Transition upload failed');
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
    <Card title="Motion-Aware Transitions">
      <p className="muted" style={{ marginTop: 0 }}>
        Balanced mode uses scene purpose, local motion, and available VLM action evidence to place
        transitions at meaningful cuts. This improves pacing only; it does not bypass Content ID.
      </p>
      <p style={{ fontSize: 12 }}>
        Built in: {(library.data?.builtins ?? []).map((item) => item.name).join(', ') || 'Loading…'} ·{' '}
        Mode: <strong>{library.data?.intensity ?? 'balanced'}</strong>
      </p>
      {error ? <ErrorState error={{ message: error }} /> : null}
      {message ? <p style={{ color: '#22c55e', fontSize: 12 }}>{message}</p> : null}

      <div className="btn-row" style={{ alignItems: 'end', flexWrap: 'wrap', marginBottom: 16 }}>
        <label style={{ minWidth: 180 }}>
          <span className="label">Display name</span>
          <input value={name} onChange={(event) => setName(event.target.value)} maxLength={100} />
        </label>
        <label>
          <span className="label">Best for</span>
          <select value={category} onChange={(event) => setCategory(event.target.value as TransitionAsset['category'])}>
            <option value="action">Action / high motion</option>
            <option value="soft">Soft / emotional</option>
            <option value="neutral">Neutral reveal</option>
          </select>
        </label>
        <input
          ref={inputRef}
          type="file"
          accept=".webm,.mov,video/webm,video/quicktime"
          onChange={(event) => void upload(event)}
          style={{ display: 'none' }}
        />
        <ActionButton onClick={() => inputRef.current?.click()} disabled={!licensed || uploading}>
          {uploading ? 'Uploading…' : 'Upload Transition'}
        </ActionButton>
      </div>
      <label style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 12, marginBottom: 16 }}>
        <input type="checkbox" checked={licensed} onChange={(event) => setLicensed(event.target.checked)} />
        <span>I own or have permission to use this transition asset.</span>
      </label>
      <p className="hint">
        Upload a transparent WEBM or MOV, no longer than 3 seconds and under 50 MB. Opaque or
        unreadable files are rejected. Built-in transitions require no downloaded asset.
      </p>

      {(library.data?.assets ?? []).length ? (
        <table>
          <thead><tr><th>Preview</th><th>Name</th><th>Category</th><th>Details</th><th /></tr></thead>
          <tbody>
            {library.data?.assets.map((asset) => (
              <tr key={asset.id}>
                <td><video muted loop controls width={90} src={`${API_URL}${asset.file_url}`} /></td>
                <td>{asset.name}</td>
                <td><Badge status="READY" label={asset.category} /></td>
                <td className="mono">{asset.width}×{asset.height} · {asset.duration_s}s · {fmtBytes(asset.file_size_bytes)}</td>
                <td><ActionButton variant="danger" onClick={() => void remove(asset)}>Delete</ActionButton></td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="muted">No custom transition overlays uploaded. Built-ins remain active.</p>}
    </Card>
  );
}

/* ── page ──────────────────────────────────────────────────────────────── */

export default function SettingsPage() {
  const health = useApi<Health>('/health');
  const storage = useApi<StorageStats>('/storage/stats');
  const render = useApi<RenderSettings>('/settings/render');
  const profiles = useApi<RenderProfile[]>('/render/profiles');

  const refreshAll = () => {
    void health.refresh();
    void storage.refresh();
    void render.refresh();
    void profiles.refresh();
  };

  return (
    <>
      <PageHeader
        title="Settings"
        subtitle="Effective configuration and channel branding. There is no settings write API; defaults are configured via environment variables (SSF_*)."
        actions={
          <button className="secondary" onClick={refreshAll}>
            Refresh
          </button>
        }
      />

      <div style={{ marginBottom: 24 }}>
        <ChannelBrandingCard />
      </div>

      <div style={{ marginBottom: 24 }}>
        <TransitionLibraryCard />
      </div>

      <StorageManagerCard
        stats={storage.data}
        loading={storage.loading}
        error={storage.error}
        onRefresh={() => void storage.refresh()}
      />

      <LiveCard
        title="General & storage"
        loading={health.loading}
        error={health.error}
        data={health.data}
        onRetry={() => void health.refresh()}
      >
        {(h) => (
            <KV
              rows={[
                [
                  'API healthy',
                  <Badge key="ok" status={h.ok ? 'HEALTHY' : 'FAILED'} label={h.ok ? 'Yes' : 'No'} />,
                ],
                ['Version', <span key="v" className="mono">{h.version}</span>],
                ['Schema version', <span key="s" className="mono">{h.schema_version}</span>],
                [
                  'Storage writable',
                  <Badge key="w" status={h.storage_writable ? 'READY' : 'FAILED'} label={h.storage_writable ? 'Yes' : 'No'} />,
                ],
                [
                  'FFmpeg available',
                  h.ffmpeg_available === null ? (
                    <span key="f" className="muted">unknown</span>
                  ) : (
                    <Badge key="f" status={h.ffmpeg_available ? 'READY' : 'MISSING'} label={h.ffmpeg_available ? 'Yes' : 'No'} />
                  ),
                ],
              ]}
            />
        )}
      </LiveCard>

      <LiveCard
        title="Effective render settings"
        loading={render.loading}
        error={render.error}
        data={render.data}
        onRetry={() => void render.refresh()}
      >
        {(r) => (
            <KV
              rows={[
                [
                  'Profile',
                  <span key="p" className="mono">
                    {r.profile_name} · v{r.profile_version}
                    {r.named_preset_selected ? '' : ' (derived from per-knob settings)'}
                  </span>,
                ],
                ['Layout', r.layout],
                ['Canvas', <span key="c" className="mono">{r.canvas}</span>],
                ['FPS', String(r.fps)],
                ['Video codec', <span key="vc" className="mono">{r.video_codec}</span>],
                ['Audio codec', <span key="ac" className="mono">{r.audio_codec}</span>],
                ['CRF', String(r.crf)],
                ['Encoder preset', <span key="pr" className="mono">{r.preset}</span>],
                ['Encoder policy', r.encoder_policy],
                [
                  'Captions',
                  <Badge key="cap" status={r.captions ? 'READY' : 'DISABLED'} label={r.captions ? 'Enabled' : 'Disabled'} />,
                ],
                [
                  'Audio mix',
                  <span key="am" className="mono">
                    source {r.audio_mix.source_volume} · narration{' '}
                    {r.audio_mix.narration_volume}
                  </span>,
                ],
                ...Object.entries(r.safe_zones).map(
                  ([k, v]) => [`Safe zone · ${k}`, <span key={k} className="mono">{fmt(v)}</span>] as [string, ReactNode],
                ),
              ]}
            />
        )}
      </LiveCard>

      <LiveCard
        title="Render presets"
        loading={profiles.loading}
        error={profiles.error}
        data={profiles.data}
        onRetry={() => void profiles.refresh()}
      >
        {(list) => (
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Version</th>
                  <th>Layout</th>
                  <th>Captions</th>
                  <th>Canvas</th>
                  <th>Encoder policy</th>
                  <th>CRF / preset</th>
                  <th>Effective</th>
                </tr>
              </thead>
              <tbody>
                {list.map((p) => (
                  <tr key={p.name}>
                    <td>{p.name}</td>
                    <td className="mono">v{p.version}</td>
                    <td>{p.layout}</td>
                    <td>
                      <Badge
                        status={p.caption_enabled ? 'READY' : 'DISABLED'}
                        label={p.caption_enabled ? 'On' : 'Off'}
                      />
                    </td>
                    <td className="mono">
                      {p.canvas_width}×{p.canvas_height} @ {p.fps}
                    </td>
                    <td>{p.encoder_policy}</td>
                    <td className="mono">
                      {p.crf} / {p.preset}
                    </td>
                    <td>
                      {p.effective ? <Badge status="READY" label="Effective" /> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
        )}
      </LiveCard>

      <div className="section-gap">
        <StaticConfigCard title="AI providers & routing" rows={AI_ROWS} />
      </div>

      <div className="section-gap">
        <StaticConfigCard title="Captions & subtitles" rows={CAPTION_ROWS} />
      </div>

      <div className="section-gap">
        <StaticConfigCard title="Vision (local detectors)" rows={VISION_ROWS} />
      </div>

      <div className="section-gap">
        <StaticConfigCard title="VLM semantic understanding" rows={VLM_ROWS} />
      </div>

      <div className="section-gap">
      </div>

      <div className="section-gap">
        <Card title="Offline AI">
          <p className="muted" style={{ marginTop: 0, fontSize: 12 }}>
            Config file values (env: SSF_*) — for reference only; secret
            settings are never displayed.
          </p>
          <p style={{ fontSize: 13 }}>
            The offline AI workflow has no dedicated settings in{' '}
            <span className="mono">config.py</span> — it is driven by job types
            (<span className="mono">ai.export</span> /{' '}
            <span className="mono">ai.import</span>) handled by the queue, with
            packages written under each project&apos;s storage folder. The
            offline workstation (Computer B) runs the standalone{' '}
            <span className="mono">ssf-ai-worker</span> CLI with its own local
            configuration; nothing is transferred automatically and no
            credentials leave Computer A.
          </p>
        </Card>
      </div>
    </>
  );
}
