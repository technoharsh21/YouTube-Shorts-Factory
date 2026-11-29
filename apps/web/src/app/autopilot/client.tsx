'use client';

import { useCallback, useEffect, useState } from 'react';
import { Badge, Card, EmptyState, MediaIcon, PageHeader, Stat } from '@/components/ui';
import { API_URL, api } from '@/lib/api';

type Short = {
  id: string;
  title: string;
  description: string;
  tags: string[];
  project_name: string;
  source_filename: string;
  short_type: string;
  video_url: string;
  thumbnail_url: string;
  subtitle_url?: string | null;
  has_subtitles?: boolean;
  review_status: 'ready_for_review' | 'approved' | 'rejected' | 'published';
  youtube_url?: string | null;
};

export default function AutopilotClient() {
  const [tab, setTab] = useState<'review' | 'reviewed'>('review');
  const [pending, setPending] = useState<Short[]>([]);
  const [reviewed, setReviewed] = useState<Short[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [editingShort, setEditingShort] = useState<Short | null>(null);
  const [srtText, setSrtText] = useState('');
  const [srtLoading, setSrtLoading] = useState(false);
  const [srtSaving, setSrtSaving] = useState(false);

  const reload = useCallback(async () => {
    try {
      const [queue, decisions] = await Promise.all([
        api<Short[]>('/autopilot/review-queue'),
        api<Short[]>('/autopilot/reviewed'),
      ]);
      setPending(queue);
      setReviewed(decisions);
      setError('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load shorts');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  useEffect(() => {
    const target = window.location.hash.slice(1);
    if (target && reviewed.some((short) => `short-${short.id}` === target)) setTab('reviewed');
    if (target && !loading) requestAnimationFrame(() => document.getElementById(target)?.scrollIntoView());
  }, [loading, pending, reviewed, tab]);

  function downloadMedia(url: string) {
    const link = document.createElement('a');
    link.href = `${API_URL}${url}?download=1`;
    link.download = '';
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  async function openSubtitleEditor(short: Short) {
    setEditingShort(short);
    setSrtText('');
    setError('');
    if (!short.subtitle_url) return;
    setSrtLoading(true);
    try {
      const res = await fetch(`${API_URL}${short.subtitle_url}`, { cache: 'no-store' });
      if (res.ok) {
        setSrtText(await res.text());
      }
    } catch {
      /* ignore load errors; user can still paste or upload */
    } finally {
      setSrtLoading(false);
    }
  }

  async function handleSrtFileUpload(file: File | undefined) {
    if (!file) return;
    setSrtText(await file.text());
  }

  async function saveSubtitles() {
    if (!editingShort) return;
    setSrtSaving(true);
    setError('');
    try {
      await api(`/shorts/${encodeURIComponent(editingShort.id)}/media/subtitles`, {
        method: 'PUT',
        json: { srt: srtText },
      });
      setEditingShort(null);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save subtitles');
    } finally {
      setSrtSaving(false);
    }
  }

  async function markPublished(short: Short) {
    if (!window.confirm('Have you published this short yourself? This only records its status here.')) return;
    const input = window.prompt('YouTube URL (optional; leave blank if unavailable):', '');
    if (input === null) return;
    setBusy(short.id);
    setError('');
    try {
      await api(`/autopilot/reviewed/${encodeURIComponent(short.id)}/publish`, {
        method: 'POST',
        json: { youtube_url: input.trim() },
      });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Action failed');
    } finally {
      setBusy(null);
    }
  }

  const items = tab === 'review' ? pending : reviewed;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-6)' }}>
      <PageHeader title="⚡ Autopilot Review" subtitle="Review rendered shorts, download them, and publish on YouTube yourself."
        actions={<button type="button" className="secondary" onClick={() => { setLoading(true); void reload(); }} disabled={loading}>↻ Refresh</button>} />
      {error && <div role="alert" style={{ color: 'var(--err)' }}>{error}</div>}
      <div className="grid-stats">
        <Stat value={pending.length} label="Available" />
        <Stat value={reviewed.length} label="Published" />
      </div>
      <div className="tabs" role="tablist" aria-label="Autopilot shorts">
        <button type="button" role="tab" aria-selected={tab === 'review'} className={`tab-btn ${tab === 'review' ? 'active' : ''}`} onClick={() => setTab('review')}>Available ({pending.length})</button>
        <button type="button" role="tab" aria-selected={tab === 'reviewed'} className={`tab-btn ${tab === 'reviewed' ? 'active' : ''}`} onClick={() => setTab('reviewed')}>Published ({reviewed.length})</button>
      </div>
      {!loading && items.length === 0 ? <EmptyState title={tab === 'review' ? 'No shorts available' : 'No published shorts'} hint="Rendered shorts will appear here when ready." /> :
        <div className="autopilot-shorts-grid">
          {items.map((short) => <Card key={short.id}>
            <div id={`short-${short.id}`} className="autopilot-short">
              <video controls preload="metadata" crossOrigin="anonymous" poster={`${API_URL}${short.thumbnail_url}`} src={`${API_URL}${short.video_url}`}>
                {short.subtitle_url && (
                  <track kind="subtitles" src={`${API_URL}${short.subtitle_url}?format=vtt`} label="Subtitles" default />
                )}
              </video>
              <div className="btn-row"><span className="chip">{short.project_name}</span><Badge status={short.short_type} label={short.short_type} /></div>
              <h3 style={{ margin: 0 }}>{short.title}</h3>
              <small className="autopilot-source">{short.source_filename}</small>
              {short.description && <p style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{short.description}</p>}
              {short.tags.length > 0 && <small>{short.tags.join(', ')}</small>}
              {short.youtube_url && <a href={short.youtube_url} target="_blank" rel="noopener noreferrer">View on YouTube ↗</a>}
              <div className="btn-row">
                <button type="button" className="secondary sm" title="Download video (MP4)" aria-label="Download video (MP4)" onClick={() => downloadMedia(short.video_url)}><MediaIcon kind="video" /> Video</button>
                {short.thumbnail_url && <button type="button" className="secondary sm" title="Download thumbnail (JPG)" aria-label="Download thumbnail (JPG)" onClick={() => downloadMedia(short.thumbnail_url)}><MediaIcon kind="thumbnail" /> Thumbnail</button>}
                {short.subtitle_url && <button type="button" className="secondary sm" title="Download subtitles (SRT)" aria-label="Download subtitles (SRT)" onClick={() => short.subtitle_url && downloadMedia(short.subtitle_url)}><MediaIcon kind="subtitles" /> SRT</button>}
                <button type="button" className="secondary sm" onClick={() => void openSubtitleEditor(short)}>{short.subtitle_url ? 'Edit SRT' : 'Add SRT'}</button>
                {tab === 'review' && <button type="button" className="sm" disabled={busy === short.id} onClick={() => void markPublished(short)}>Mark Published</button>}
              </div>
            </div>
          </Card>)}
        </div>}
      {editingShort && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Edit SRT Subtitles"
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0, 0, 0, 0.6)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 16,
            zIndex: 50,
          }}
        >
          <div className="card" style={{ width: 'min(640px, 100%)', display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <h3 style={{ margin: 0 }}>Subtitles (.srt) — {editingShort.title}</h3>
              <button type="button" className="ghost sm" onClick={() => setEditingShort(null)} aria-label="Close">✕</button>
            </div>
            <p className="hint" style={{ margin: 0 }}>
              Paste or edit SRT subtitles below, or upload an existing <code>.srt</code> file. Download the saved SRT to upload directly in YouTube Studio.
            </p>
            <label className="btn-row" style={{ alignItems: 'center' }}>
              <span className="hint">Upload .srt file:</span>
              <input
                type="file"
                accept=".srt,text/plain"
                onChange={(e) => void handleSrtFileUpload(e.target.files?.[0])}
              />
            </label>
            <textarea
              rows={12}
              value={srtLoading ? 'Loading subtitles…' : srtText}
              disabled={srtLoading || srtSaving}
              onChange={(e) => setSrtText(e.target.value)}
              placeholder={"1\n00:00:00,000 --> 00:00:02,500\nYour subtitle line here"}
              style={{ fontFamily: 'monospace', width: '100%' }}
            />
            <div className="btn-row" style={{ justifyContent: 'flex-end' }}>
              <button type="button" className="secondary sm" onClick={() => setEditingShort(null)} disabled={srtSaving}>Cancel</button>
              <button type="button" className="sm" onClick={() => void saveSubtitles()} disabled={srtLoading || srtSaving || !srtText.trim()}>
                {srtSaving ? 'Saving…' : 'Save SRT'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
