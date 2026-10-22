'use client';

import { useEffect, useState } from 'react';

import { Badge, Card, EmptyState, ErrorState, KV, Loading, PageHeader, Stat } from '@/components/ui';
import { api, mediaUrl, useApi } from '@/lib/api';

/* ── shapes from youtube_routes.py ─────────────────────────────────────── */

type YouTubeConnection = {
  status: string;
  /** "fake" = in-package simulator (nothing reaches YouTube), "google" = real. */
  client_mode?: string;
  channel_id?: string | null;
  channel_title?: string | null;
  channel_thumbnail_url?: string | null;
  connected_at?: string | null;
};

type ShortResponse = {
  id: string;
  status: string;
  meta?: Record<string, unknown> | null;
  output_path?: string | null;
  review?: { status: string } | null;
  created_at: string;
};

type Publishable = {
  short_id: string;
  publishable: boolean;
  reasons: string[];
};

type YouTubeUpload = {
  id: string;
  short_id: string;
  status: string;
  youtube_video_id?: string | null;
  title?: string | null;
  privacy_status?: string | null;
  failure_reason?: string | null;
  thumbnail_status?: string | null;
  created_at?: string | null;
};

type YouTubeSchedule = {
  id: string;
  short_id: string;
  state: string;
  scheduled_at_utc: string;
  timezone: string;
  privacy_status: string;
  title?: string | null;
  youtube_video_id?: string | null;
  failure_reason?: string | null;
  published_at?: string | null;
};

type ScheduleForm = {
  date: string;
  time: string;
  timezone: string;
  title: string;
  description: string;
  tags: string;
  category_id: string;
  privacy_status: string;
  self_declared_made_for_kids: string;
};

/* ── helpers ───────────────────────────────────────────────────────────── */

function fmtDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  try { return new Date(iso).toLocaleString(); } catch { return iso; }
}

export default function YouTubePage() {
  const connection = useApi<YouTubeConnection>('/youtube/status');

  /* selected short */
  const [shortId, setShortId] = useState('');
  const shortDetail = useApi<ShortResponse>(
    shortId ? `/shorts/${encodeURIComponent(shortId)}` : null,
  );
  const publishable = useApi<Publishable>(
    shortId ? `/shorts/${encodeURIComponent(shortId)}/publishable` : null,
  );
  const uploads = useApi<YouTubeUpload[]>(
    shortId ? `/shorts/${encodeURIComponent(shortId)}/youtube/uploads` : null,
  );
  const schedules = useApi<YouTubeSchedule[]>(
    shortId ? `/shorts/${encodeURIComponent(shortId)}/youtube/schedules` : null,
  );
  const playlists = useApi<Array<{ id: string; title: string; item_count: number }>>(
    connection.data?.status === 'connected' ? '/youtube/playlists' : null,
  );

  /* action states */
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [scheduling, setScheduling] = useState(false);
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [connectBusy, setConnectBusy] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [selectedPlaylistId, setSelectedPlaylistId] = useState<string>('');
  const [playlistBusy, setPlaylistBusy] = useState<string | null>(null);

  /* schedule form */
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [sf, setSf] = useState<ScheduleForm>({
    date: '', time: '12:00', timezone: tz, title: '', description: '',
    tags: '', category_id: '', privacy_status: 'public', self_declared_made_for_kids: 'false',
  });

  const connected = connection.data?.status === 'connected';
  const canUpload =
    shortDetail.data != null &&
    shortDetail.data.status === 'completed' &&
    shortDetail.data.review?.status === 'approved';
  const notPublishable = publishable.data && !publishable.data.publishable;
  const noShort = !shortId;

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    const ytStatus = params.get('youtube');
    const reason = params.get('reason');
    if (ytStatus === 'ok') {
      connection.refresh();
      setActionMsg('Successfully connected YouTube Channel!');
    } else if (ytStatus === 'error') {
      setActionMsg(`Connection error: ${reason || 'Failed to complete Google OAuth consent.'}`);
    }
  }, []);

  async function connectYouTube() {
    setConnectBusy(true);
    try {
      const { auth_url } = await api<{ auth_url: string }>('/youtube/connect');
      window.open(auth_url, '_blank', 'noopener');
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setConnectBusy(false);
    }
  }

  async function disconnectYouTube() {
    setDisconnecting(true);
    setActionMsg(null);
    try {
      await api('/youtube/disconnect', { method: 'POST' });
      connection.refresh();
      setActionMsg('Disconnected.');
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setDisconnecting(false);
    }
  }

  useEffect(() => {
    if (shortDetail.data?.meta) {
      const m = shortDetail.data.meta as {
        title?: string;
        description?: string;
        tags?: string[];
      };
      const req = (shortDetail.data as unknown as { requirements?: { title?: string; tags?: string[] } }).requirements;
      setSf((prev) => ({
        ...prev,
        title: prev.title || m.title || req?.title || '',
        description: prev.description || m.description || '',
        tags: prev.tags || (m.tags ? m.tags.join(', ') : req?.tags ? req.tags.join(', ') : ''),
      }));
    }
  }, [shortDetail.data]);

  // Auto-poll upload list while jobs are active
  useEffect(() => {
    const hasActiveUpload = (uploads.data ?? []).some(
      (u) =>
        u.status === 'pending' ||
        u.status === 'uploading' ||
        u.thumbnail_status === 'pending' ||
        u.thumbnail_status === 'uploading'
    );
    if (!hasActiveUpload && !uploading) return;

    const timer = setInterval(() => {
      void uploads.refresh();
      void shortDetail.refresh();
    }, 2000);
    return () => clearInterval(timer);
  }, [uploads.data, uploading]);

  async function uploadShort() {
    if (!shortId) return;
    setUploading(true);
    setUploadError(null);
    setActionMsg(null);
    try {
      await api(`/shorts/${encodeURIComponent(shortId)}/youtube/upload`, {
        method: 'POST',
        json: {
          title: sf.title.trim() || undefined,
          description: sf.description.trim() || '',
          tags: sf.tags.trim() || '',
          category_id: sf.category_id || undefined,
          privacy_status: sf.privacy_status || 'public',
          self_declared_made_for_kids: sf.self_declared_made_for_kids === 'true' ? true :
            sf.self_declared_made_for_kids === 'false' ? false : undefined,
          playlist_id: selectedPlaylistId || undefined,
          force: true,
        },
      });
      setActionMsg('Upload started — video and thumbnail are uploading...');
      void uploads.refresh();
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  }

  async function scheduleShort() {
    if (!shortId || !sf.date || !sf.time) return;
    setScheduling(true);
    setScheduleError(null);
    setActionMsg(null);
    try {
      await api(`/shorts/${encodeURIComponent(shortId)}/youtube/schedule`, {
        method: 'POST',
        json: {
          date: sf.date,
          time: sf.time,
          timezone: sf.timezone,
          title: sf.title || undefined,
          description: sf.description || undefined,
          tags: sf.tags ? sf.tags.split(',').map((t) => t.trim()).filter(Boolean) : undefined,
          category_id: sf.category_id || undefined,
          self_declared_made_for_kids:
            sf.self_declared_made_for_kids === 'true' ? true :
            sf.self_declared_made_for_kids === 'false' ? false : undefined,
        },
      });
      setActionMsg('Scheduled.');
      void schedules.refresh();
    } catch (e) {
      setScheduleError(e instanceof Error ? e.message : String(e));
    } finally {
      setScheduling(false);
    }
  }

  async function cancelSchedule(id: string) {
    try {
      await api(`/youtube/schedules/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
      setActionMsg('Schedule cancelled.');
      void schedules.refresh();
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    }
  }

  async function pauseSchedule(id: string) {
    try {
      await api(`/youtube/schedules/${encodeURIComponent(id)}/pause`, { method: 'POST' });
      setActionMsg('Schedule paused (will not upload while paused).');
      void schedules.refresh();
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    }
  }

  async function resumeSchedule(id: string) {
    try {
      await api(`/youtube/schedules/${encodeURIComponent(id)}/resume`, { method: 'POST' });
      setActionMsg('Schedule resumed.');
      void schedules.refresh();
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    }
  }

  async function retryThumbnail(uploadId: string) {
    try {
      await api(`/youtube/uploads/${encodeURIComponent(uploadId)}/retry-thumbnail`, { method: 'POST' });
      setActionMsg('Thumbnail retry enqueued.');
      void uploads.refresh();
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    }
  }

  async function addToPlaylist(sid: string, pid: string, uploadRecordId?: string) {
    setPlaylistBusy(uploadRecordId || 'busy');
    setActionMsg(null);
    try {
      await api(`/shorts/${encodeURIComponent(sid)}/youtube/add-to-playlist`, {
        method: 'POST',
        json: { playlist_id: pid },
      });
      setActionMsg('Added video to YouTube playlist successfully!');
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setPlaylistBusy(null);
    }
  }

  return (
    <>
      <PageHeader
        title="YouTube"
        subtitle="Connect your channel, upload approved shorts, and manage scheduled releases."
      />

      {actionMsg && !actionMsg.startsWith('Error') && (
        <div className="success-box">{actionMsg}</div>
      )}
      {uploadError && <ErrorState error={{ message: uploadError }} />}
      {scheduleError && <ErrorState error={{ message: scheduleError }} />}

      {/* Connection card */}
      <Card title="Channel connection">
        {connection.loading && !connection.data && <Loading label="Checking connection…" />}
        {connection.error && !connection.data && (
          <ErrorState error={connection.error} onRetry={connection.refresh} />
        )}
        {connection.data && (
          <div className="grid cols-2">
            <div>
              <div className="kv">
                <KV rows={[
                  ['Status', connected
                    ? <Badge key="st" status="connected" label="Connected" />
                    : <Badge key="st" status="disconnected" label="Not connected" />
                  ],
                  ['Client', connection.data.client_mode === 'google'
                    ? <Badge key="cm" status="healthy" label="Real YouTube API" />
                    : <Badge key="cm" status="not_configured" label="Fake simulator (nothing uploads)" />
                  ],
                  connected && connection.data.channel_id ? ['Channel ID', connection.data.channel_id] : null,
                  connected && connection.data.channel_title ? ['Channel', connection.data.channel_title] : null,
                  connected && connection.data.connected_at
                    ? ['Connected since', fmtDate(connection.data.connected_at)]
                    : null,
                ]} />
              </div>
            </div>
            <div>
              {connected && connection.data.channel_thumbnail_url && (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={connection.data.channel_thumbnail_url}
                  alt=""
                  width={64}
                  height={64}
                  style={{ borderRadius: 32 }}
                />
              )}
              <div className="btn-row" style={{ marginTop: 12 }}>
                {!connected ? (
                  <button
                    disabled={connectBusy}
                    onClick={() => void connectYouTube()}
                    title="Opens Google's OAuth consent screen in a new tab"
                  >
                    {connectBusy ? 'Opening…' : 'Connect YouTube'}
                  </button>
                ) : (
                  <button
                    className="danger"
                    disabled={disconnecting}
                    onClick={() => void disconnectYouTube()}
                    title="Revoke tokens and disconnect"
                  >
                    {disconnecting ? 'Disconnecting…' : 'Disconnect'}
                  </button>
                )}
              </div>
            </div>
          </div>
        )}
      </Card>

      {/* Short picker */}
      <div className="section-gap" />
      <Card title="Upload / schedule a short">
        <p style={{ fontSize: 13, color: 'var(--muted)', marginTop: 0 }}>
          Paste a short ID to see its YouTube upload and schedule state.
          You can find short IDs on the{' '}
          <a href="/shorts" style={{ color: 'var(--accent)' }}>Shorts</a> page.
        </p>
        <div className="field" style={{ maxWidth: 480 }}>
          <label htmlFor="yt-short-id">Short ID</label>
          <input
            id="yt-short-id"
            value={shortId}
            onChange={(e) => setShortId(e.target.value.trim())}
            placeholder="e.g. a1b2c3d4e5f6…"
            style={{ fontFamily: 'ui-monospace, monospace' }}
          />
        </div>

        {shortId && shortDetail.loading && <Loading label="Loading short…" />}
        {shortDetail.error && !shortDetail.data && (
          <ErrorState error={shortDetail.error} onRetry={shortDetail.refresh} />
        )}

        {shortDetail.data && (
          <>
            <div className="grid stats" style={{ marginTop: 12 }}>
              <Stat value={shortDetail.data.status} label="Short status" />
              {shortDetail.data.review && (
                <Stat value={shortDetail.data.review.status} label="Review" />
              )}
            </div>

            {/* Publishability gate */}
            {publishable.loading && <Loading label="Checking publishability…" />}
            {publishable.data && (
              <div style={{ marginTop: 12 }}>
                {publishable.data.publishable ? (
                  <div className="success-box">This short is approved for upload.</div>
                ) : (
                  <div className="error-box">
                    Not publishable: {publishable.data.reasons.join('; ')}.
                  </div>
                )}
              </div>
            )}

            {/* Custom Cover Thumbnail Preview */}
            <div style={{ display: 'flex', gap: 14, alignItems: 'center', marginTop: 14, padding: '10px 14px', border: '1px solid var(--border)', borderRadius: 6, backgroundColor: 'rgba(255,255,255,0.02)' }}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={mediaUrl(`/shorts/${shortId}/media/thumbnail`)}
                alt="Thumbnail"
                style={{ width: 64, height: 96, objectFit: 'cover', borderRadius: 4, border: '1px solid var(--border)' }}
                onError={(e) => {
                  (e.target as HTMLElement).style.display = 'none';
                }}
              />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 13, fontWeight: 600 }}>Custom Cover Thumbnail</div>
                <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>
                  This vertical cover frame will be automatically uploaded and set on your YouTube Short.
                </div>
              </div>
            </div>

            {/* Upload + schedule actions */}
            {connected && (
              <div className="grid cols-2" style={{ marginTop: 16 }}>
                <div>
                  <h3 style={{ fontSize: 14, marginBottom: 8 }}>Upload now</h3>
                  <div className="field">
                    <label htmlFor="yt-title">Title override (optional)</label>
                    <input
                      id="yt-title"
                      value={sf.title}
                      onChange={(e) => setSf((p) => ({ ...p, title: e.target.value }))}
                      placeholder="Leave blank to use the short's title"
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="yt-desc">Description</label>
                    <textarea
                      id="yt-desc"
                      value={sf.description}
                      onChange={(e) => setSf((p) => ({ ...p, description: e.target.value }))}
                      placeholder="Optional description"
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="yt-tags">Tags (comma-separated)</label>
                    <input
                      id="yt-tags"
                      value={sf.tags}
                      onChange={(e) => setSf((p) => ({ ...p, tags: e.target.value }))}
                      placeholder="tag1, tag2, tag3"
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="yt-privacy">Visibility</label>
                    <select
                      id="yt-privacy"
                      value={sf.privacy_status}
                      onChange={(e) => setSf((p) => ({ ...p, privacy_status: e.target.value }))}
                    >
                      <option value="public">Public (Everyone can watch)</option>
                      <option value="unlisted">Unlisted (Anyone with link)</option>
                      <option value="private">Private (Only you)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="yt-mfk">Made for kids</label>
                    <select
                      id="yt-mfk"
                      value={sf.self_declared_made_for_kids}
                      onChange={(e) => setSf((p) => ({ ...p, self_declared_made_for_kids: e.target.value }))}
                    >
                      <option value="">Not set</option>
                      <option value="false">Not made for kids</option>
                      <option value="true">Made for kids</option>
                    </select>
                  </div>
                  {playlists.data && playlists.data.length > 0 && (
                    <div className="field">
                      <label htmlFor="yt-playlist-sel">Add to YouTube Playlist (optional)</label>
                      <select
                        id="yt-playlist-sel"
                        value={selectedPlaylistId}
                        onChange={(e) => setSelectedPlaylistId(e.target.value)}
                      >
                        <option value="">None (Upload only)</option>
                        {playlists.data.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.title} ({p.item_count} items)
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                  <button
                    disabled={uploading || !canUpload || notPublishable !== false}
                    title={
                      noShort
                        ? 'Enter a short ID first'
                        : !canUpload
                          ? 'Short must be completed and approved'
                          : notPublishable
                            ? `Not publishable: ${publishable.data?.reasons.join('; ')}`
                            : 'Upload immediately to YouTube'
                    }
                    onClick={() => void uploadShort()}
                  >
                    {uploading ? 'Uploading…' : 'Upload to YouTube'}
                  </button>
                  {!connected && (
                    <p className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                      Connect your channel above to enable uploads.
                    </p>
                  )}
                </div>

                <div>
                  <h3 style={{ fontSize: 14, marginBottom: 8 }}>Schedule for later</h3>
                  <div className="grid" style={{ gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                    <div className="field" style={{ margin: 0 }}>
                      <label htmlFor="yt-date">Date (YYYY-MM-DD)</label>
                      <input
                        id="yt-date"
                        type="date"
                        value={sf.date}
                        onChange={(e) => setSf((p) => ({ ...p, date: e.target.value }))}
                      />
                    </div>
                    <div className="field" style={{ margin: 0 }}>
                      <label htmlFor="yt-time">Time (HH:MM)</label>
                      <input
                        id="yt-time"
                        type="time"
                        value={sf.time}
                        onChange={(e) => setSf((p) => ({ ...p, time: e.target.value }))}
                      />
                    </div>
                  </div>
                  <div className="field" style={{ marginTop: 8 }}>
                    <label htmlFor="yt-tz">Timezone</label>
                    <input
                      id="yt-tz"
                      value={sf.timezone}
                      onChange={(e) => setSf((p) => ({ ...p, timezone: e.target.value }))}
                      placeholder="e.g. America/New_York"
                    />
                  </div>
                  <button
                    disabled={scheduling || !canUpload || notPublishable !== false || !sf.date || !sf.time}
                    title={
                      !sf.date || !sf.time
                        ? 'Enter a date and time'
                        : !canUpload
                          ? 'Short must be completed and approved'
                          : notPublishable
                            ? `Not publishable: ${publishable.data?.reasons.join('; ')}`
                            : 'Schedule a future publish time'
                    }
                    onClick={() => void scheduleShort()}
                  >
                    {scheduling ? 'Scheduling…' : 'Schedule'}
                  </button>
                </div>
              </div>
            )}

            {!connected && shortDetail.data && (
              <p className="muted" style={{ fontSize: 12, marginTop: 12 }}>
                Connect your YouTube channel above to upload or schedule this short.
              </p>
            )}

            {/* Existing uploads */}
            {(uploads.data || uploads.loading) && (
              <div className="section-gap">
                <h3 style={{ fontSize: 14, marginBottom: 8 }}>Upload history</h3>
                {uploads.loading && <Loading label="Loading uploads…" />}
                {uploads.error && <ErrorState error={uploads.error} onRetry={uploads.refresh} />}
                {uploads.data && uploads.data.length === 0 && (
                  <div className="muted" style={{ fontSize: 12 }}>No uploads for this short yet.</div>
                )}
                {uploads.data && uploads.data.length > 0 && (
                  <div className="card">
                    <table>
                      <thead>
                        <tr>
                          <th>Upload ID</th>
                          <th>Status</th>
                          <th>YouTube video</th>
                          <th>Privacy</th>
                          <th>Thumbnail</th>
                          <th>Playlist</th>
                          <th>Error</th>
                        </tr>
                      </thead>
                      <tbody>
                        {uploads.data.map((u) => (
                          <tr key={u.id}>
                            <td className="mono">{u.id.slice(0, 12)}…</td>
                            <td><Badge status={u.status} /></td>
                            <td>
                              {u.youtube_video_id ? (
                                <a
                                  href={`https://www.youtube.com/watch?v=${u.youtube_video_id}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="mono"
                                  style={{ color: 'var(--accent)' }}
                                >
                                  {u.youtube_video_id}
                                </a>
                              ) : (
                                <span className="muted">—</span>
                              )}
                            </td>
                            <td>{u.privacy_status ?? '—'}</td>
                            <td>
                              <span className={`badge ${u.thumbnail_status === 'uploaded' ? 'ok' : u.thumbnail_status === 'failed' ? 'err' : 'muted'}`}>
                                {u.thumbnail_status ?? '—'}
                              </span>
                              {u.thumbnail_status === 'failed' && (
                                <button
                                  className="secondary"
                                  style={{ marginLeft: 8, padding: '3px 8px', fontSize: 11 }}
                                  onClick={() => void retryThumbnail(u.id)}
                                  title="Retry thumbnail upload"
                                >
                                  Retry thumb
                                </button>
                              )}
                            </td>
                            <td>
                              {u.status === 'uploaded' && u.youtube_video_id ? (
                                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                                  <select
                                    style={{ fontSize: 11, padding: '2px 6px', maxWidth: 140 }}
                                    defaultValue=""
                                    disabled={playlistBusy === u.id || !playlists.data || playlists.data.length === 0}
                                    onChange={(e) => {
                                      if (e.target.value) {
                                        void addToPlaylist(shortId, e.target.value, u.id);
                                        e.target.value = '';
                                      }
                                    }}
                                  >
                                    <option value="" disabled>Add to playlist…</option>
                                    {playlists.data?.map((p) => (
                                      <option key={p.id} value={p.id}>{p.title}</option>
                                    ))}
                                  </select>
                                  {playlistBusy === u.id && <span style={{ fontSize: 10 }}>Adding…</span>}
                                </div>
                              ) : (
                                <span className="muted">—</span>
                              )}
                            </td>
                            <td style={{ fontSize: 12 }}>
                              {u.failure_reason ? (
                                <span style={{ color: 'var(--err)' }} title={u.failure_reason}>
                                  {u.failure_reason.slice(0, 80)}…
                                </span>
                              ) : (
                                <span className="muted">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            {/* Existing schedules */}
            {(schedules.data || schedules.loading) && (
              <div className="section-gap">
                <h3 style={{ fontSize: 14, marginBottom: 8 }}>Schedules</h3>
                {schedules.loading && <Loading label="Loading schedules…" />}
                {schedules.error && <ErrorState error={schedules.error} onRetry={schedules.refresh} />}
                {schedules.data && schedules.data.length === 0 && (
                  <div className="muted" style={{ fontSize: 12 }}>No schedules for this short yet.</div>
                )}
                {schedules.data && schedules.data.length > 0 && (
                  <div className="card">
                    <table>
                      <thead>
                        <tr>
                          <th>Schedule ID</th>
                          <th>State</th>
                          <th>Scheduled at (UTC)</th>
                          <th>Timezone</th>
                          <th>Privacy</th>
                          <th>YouTube video</th>
                          <th>Failure</th>
                          <th>Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {schedules.data.map((s) => (
                          <tr key={s.id}>
                            <td className="mono">{s.id.slice(0, 12)}…</td>
                            <td><Badge status={s.state} /></td>
                            <td className="mono">{fmtDate(s.scheduled_at_utc)}</td>
                            <td>{s.timezone}</td>
                            <td>{s.privacy_status}</td>
                            <td>{s.youtube_video_id ?? '—'}</td>
                            <td style={{ fontSize: 12 }}>
                              {s.failure_reason ? (
                                <span style={{ color: 'var(--err)' }} title={s.failure_reason}>
                                  {s.failure_reason.slice(0, 80)}…
                                </span>
                              ) : (
                                <span className="muted">—</span>
                              )}
                            </td>
                            <td>
                              {s.state === 'pending' || s.state === 'scheduled' || s.state === 'retry_wait' ? (
                                <div style={{ display: 'flex', gap: 6 }}>
                                  <button
                                    className="secondary"
                                    style={{ padding: '3px 8px', fontSize: 11 }}
                                    onClick={() => void pauseSchedule(s.id)}
                                    title="Pause this scheduled upload"
                                  >
                                    ⏸️ Pause
                                  </button>
                                  <button
                                    className="danger"
                                    style={{ padding: '3px 8px', fontSize: 11 }}
                                    onClick={() => void cancelSchedule(s.id)}
                                    title="Cancel this schedule"
                                  >
                                    Cancel
                                  </button>
                                </div>
                              ) : s.state === 'paused' ? (
                                <div style={{ display: 'flex', gap: 6 }}>
                                  <button
                                    className="primary"
                                    style={{ padding: '3px 8px', fontSize: 11 }}
                                    onClick={() => void resumeSchedule(s.id)}
                                    title="Resume this scheduled upload"
                                  >
                                    ▶️ Resume
                                  </button>
                                  <button
                                    className="danger"
                                    style={{ padding: '3px 8px', fontSize: 11 }}
                                    onClick={() => void cancelSchedule(s.id)}
                                    title="Cancel this schedule"
                                  >
                                    Cancel
                                  </button>
                                </div>
                              ) : s.state === 'processing' ? (
                                <span className="running" style={{ fontSize: 11 }}>Uploading…</span>
                              ) : (
                                <span className="muted">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </Card>
    </>
  );
}
