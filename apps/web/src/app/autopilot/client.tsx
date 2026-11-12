'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { Badge, Card, EmptyState, PageHeader, Stat } from '@/components/ui';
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
  review_status: 'ready_for_review' | 'approved' | 'rejected' | 'published';
  youtube_url?: string | null;
};

export default function AutopilotClient() {
  const [tab, setTab] = useState<'review' | 'reviewed'>('review');
  const [filter, setFilter] = useState<'approved' | 'rejected' | 'published'>('approved');
  const [pending, setPending] = useState<Short[]>([]);
  const [reviewed, setReviewed] = useState<Short[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');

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

  async function decide(short: Short, action: 'approve' | 'reject' | 'publish') {
    let youtube_url: string | undefined;
    if (action === 'publish') {
      if (!window.confirm('Have you published this short yourself? This only records its status here.')) return;
      const input = window.prompt('YouTube URL (optional; leave blank if unavailable):', '');
      if (input === null) return;
      youtube_url = input.trim();
    }
    setBusy(short.id);
    setError('');
    try {
      await api(action === 'publish'
        ? `/autopilot/reviewed/${encodeURIComponent(short.id)}/publish`
        : `/autopilot/review-queue/${encodeURIComponent(short.id)}/${action}`, {
        method: 'POST',
        json: action === 'publish' ? { youtube_url } : {},
      });
      await reload();
      if (action !== 'reject') setFilter(action === 'publish' ? 'published' : 'approved');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Action failed');
    } finally {
      setBusy(null);
    }
  }

  const items = tab === 'review' ? pending : reviewed.filter((short) => short.review_status === filter);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-6)' }}>
      <PageHeader title="⚡ Autopilot Review" subtitle="Review rendered shorts, download them, and publish on YouTube yourself."
        actions={<button type="button" className="secondary" onClick={() => { setLoading(true); void reload(); }} disabled={loading}>↻ Refresh</button>} />
      {error && <div role="alert" style={{ color: 'var(--err)' }}>{error}</div>}
      <div className="grid-stats">
        <Stat value={pending.length} label="Needs Review" />
        {(['approved', 'rejected', 'published'] as const).map((status) => (
          <Stat key={status} value={reviewed.filter((short) => short.review_status === status).length} label={status[0].toUpperCase() + status.slice(1)} />
        ))}
      </div>
      <div className="tabs" role="tablist" aria-label="Autopilot shorts">
        <button type="button" role="tab" aria-selected={tab === 'review'} className={`tab-btn ${tab === 'review' ? 'active' : ''}`} onClick={() => setTab('review')}>Needs Review ({pending.length})</button>
        <button type="button" role="tab" aria-selected={tab === 'reviewed'} className={`tab-btn ${tab === 'reviewed' ? 'active' : ''}`} onClick={() => setTab('reviewed')}>Reviewed ({reviewed.length})</button>
      </div>
      {tab === 'reviewed' && <div className="btn-row" role="group" aria-label="Filter reviewed shorts">
        {(['approved', 'rejected', 'published'] as const).map((status) => (
          <button key={status} type="button" className={filter === status ? '' : 'secondary'} aria-pressed={filter === status} onClick={() => setFilter(status)}>{status[0].toUpperCase() + status.slice(1)}</button>
        ))}
      </div>}
      {!loading && items.length === 0 ? <EmptyState title={tab === 'review' ? 'No shorts awaiting review' : `No ${filter} shorts`} hint="Rendered shorts will appear here when ready." /> :
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 'var(--sp-4)' }}>
          {items.map((short) => <Card key={short.id}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <video controls preload="metadata" poster={`${API_URL}${short.thumbnail_url}`} src={`${API_URL}${short.video_url}`} style={{ width: '100%', maxHeight: 380 }} />
              <div className="btn-row"><span className="chip">{short.project_name}</span><Badge status={short.short_type} label={short.short_type} /><Badge status={short.review_status} label={short.review_status} /></div>
              <h3 style={{ margin: 0 }}>{short.title}</h3>
              <small>{short.source_filename}</small>
              {short.description && <p style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{short.description}</p>}
              {short.tags.length > 0 && <small>{short.tags.join(', ')}</small>}
              {short.youtube_url && <a href={short.youtube_url} target="_blank" rel="noopener noreferrer">View on YouTube ↗</a>}
              <div className="btn-row">
                <a className="btn secondary sm" download href={`${API_URL}${short.video_url}?download=1`}>Download MP4 ⤓</a>
                <a className="btn secondary sm" download href={`${API_URL}${short.thumbnail_url}?download=1`}>Download Thumbnail ⤓</a>
                <Link className="btn secondary sm" href={`/shorts/${short.id}`}>Details ↗</Link>
                {tab === 'review' && <>
                  <button type="button" className="danger sm" disabled={busy === short.id} onClick={() => void decide(short, 'reject')}>Reject</button>
                  <button type="button" className="sm" disabled={busy === short.id} onClick={() => void decide(short, 'approve')}>Approve</button>
                </>}
                {short.review_status === 'approved' && <button type="button" className="sm" disabled={busy === short.id} onClick={() => void decide(short, 'publish')}>Mark Published</button>}
              </div>
            </div>
          </Card>)}
        </div>}
    </div>
  );
}
