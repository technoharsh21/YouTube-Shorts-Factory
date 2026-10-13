'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { Badge, EmptyState, ErrorState, Loading, PageHeader } from '@/components/ui';
import { fmtAgo, mediaUrl, useApi, usePolling } from '@/lib/api';

type Project = { id: string; name: string };

type Short = {
  id: string;
  candidate_id: string;
  source_id: string;
  status: string;
  error: string | null;
  output_path: string | null;
  narration: Record<string, unknown> | null;
  meta: {
    validation?: Record<string, unknown>;
    captions?: {
      enabled?: boolean;
      source?: string;
      caption_count?: number;
      ass_path?: string;
      srt_path?: string;
      word_timing_derived?: boolean;
      resolved_font?: string;
    };
    thumbnail?: {
      generated?: boolean;
      path?: string;
      strategy?: string;
      width?: number;
      height?: number;
    };
  } | null;
  review?: {
    status: string;
    reviewer: string;
    approved_at?: string | null;
  } | null;
  version?: {
    version_number: number;
    parent_short_id: string | null;
    lineage: string[];
  } | null;
  created_at: string;
};

const TERMINAL = ['completed', 'failed', 'cancelled'];

type View = 'grid' | 'list';
type Filter = 'all' | 'review' | 'approved' | 'processing' | 'failed';

const REVIEW_STATES = {
  review: ['ready_for_review', 'reviewing', 'needs_changes'],
  approved: ['approved'],
};

export default function ShortsPage() {
  const projects = useApi<Project[]>('/projects/');
  const [projectId, setProjectId] = useState('');
  const [view, setView] = useState<View>('grid');
  const [filter, setFilter] = useState<Filter>('all');

  // Data flow preserved from the previous page: GET /shorts/?project_id=…,
  // re-polled every 2 s while any short is non-terminal.
  const shorts = usePolling<Short[]>(
    projectId ? `/shorts/?project_id=${encodeURIComponent(projectId)}` : null,
    (list) => list.some((s) => !TERMINAL.includes(s.status)),
    2000,
  );

  // Stable numbering: Short 01..N by creation order.
  const ordered = useMemo(
    () =>
      [...(shorts.data ?? [])].sort(
        (a, b) => a.created_at.localeCompare(b.created_at),
      ),
    [shorts.data],
  );
  const numberById = useMemo(() => {
    const m = new Map<string, number>();
    ordered.forEach((s, i) => m.set(s.id, i + 1));
    return m;
  }, [ordered]);

  const filtered = useMemo(() => {
    switch (filter) {
      case 'review':
        return ordered.filter(
          (s) => s.review && REVIEW_STATES.review.includes(s.review.status),
        );
      case 'approved':
        return ordered.filter(
          (s) => s.review && REVIEW_STATES.approved.includes(s.review.status),
        );
      case 'processing':
        return ordered.filter((s) => !TERMINAL.includes(s.status));
      case 'failed':
        return ordered.filter((s) => s.status === 'failed');
      default:
        return ordered;
    }
  }, [ordered, filter]);

  const awaitingReview = ordered.filter(
    (s) => s.review && REVIEW_STATES.review.includes(s.review.status),
  );

  const filterCounts: Record<Filter, number> = {
    all: ordered.length,
    review: awaitingReview.length,
    approved: ordered.filter((s) => s.review?.status === 'approved').length,
    processing: ordered.filter((s) => !TERMINAL.includes(s.status)).length,
    failed: ordered.filter((s) => s.status === 'failed').length,
  };

  return (
    <>
      <PageHeader
        title="Shorts library"
        subtitle="Every short rendered for the selected project — review, versions, captions, downloads."
        actions={
          <button
            className="secondary"
            disabled={!projectId || shorts.loading}
            onClick={() => void shorts.refresh()}
          >
            Refresh
          </button>
        }
      />

      <ErrorState error={projects.error} onRetry={projects.refresh} />
      {projects.loading && !projects.data && <Loading label="Loading projects…" />}
      {projects.data && projects.data.length === 0 && (
        <EmptyState
          title="No projects yet"
          hint="Create a project, import a video and run the pipeline before shorts appear here."
          action={<Link className="btn" href="/projects">Go to Projects</Link>}
        />
      )}

      {projects.data && projects.data.length > 0 && (
        <div className="card" style={{ marginBottom: 20 }}>
          <div className="field" style={{ margin: 0 }}>
            <label htmlFor="shorts-project">Project</label>
            <select
              id="shorts-project"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
            >
              <option value="">Select a project…</option>
              {projects.data.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
        </div>
      )}

      <ErrorState error={shorts.error} onRetry={shorts.refresh} />
      {shorts.loading && shorts.data === null && <Loading label="Loading shorts…" />}

      {!projectId && projects.data && projects.data.length > 0 && (
        <EmptyState title="Pick a project" hint="Select a project above to list its shorts." />
      )}

      {projectId && shorts.data && shorts.data.length === 0 && (
        <EmptyState
          title="No shorts yet"
          hint={
            <>
              Request one from a project page: open a finished moment run and press &ldquo;Render
              short&rdquo; on a selected candidate — or generate several at once with a{' '}
              <Link href="/batches">batch</Link>.
            </>
          }
        />
      )}

      {projectId && shorts.data && shorts.data.length > 0 && (
        <>
          {/* Toolbar: filters + view toggle + queue entry */}
          <div className="flex items-center justify-between gap-3" style={{ flexWrap: 'wrap', marginBottom: 16 }}>
            <div className="btn-row" role="group" aria-label="Filter shorts">
              {(
                [
                  ['all', 'All'],
                  ['review', `Awaiting review`],
                  ['approved', 'Approved'],
                  ['processing', 'Processing'],
                  ['failed', 'Failed'],
                ] as [Filter, string][]
              ).map(([f, label]) => (
                <button
                  key={f}
                  type="button"
                  className={filter === f ? '' : 'secondary'}
                  aria-pressed={filter === f}
                  onClick={() => setFilter(f)}
                >
                  {label} ({filterCounts[f]})
                </button>
              ))}
            </div>
            <div className="btn-row">
              {awaitingReview.length > 0 && (
                <Link
                  className="btn"
                  href="/autopilot"
                  style={{
                    background: 'linear-gradient(135deg, var(--accent) 0%, #3b82f6 100%)',
                    color: '#fff',
                    fontWeight: 700,
                  }}
                >
                  🚀 Review in Autopilot ({awaitingReview.length})
                </Link>
              )}
              <div role="group" aria-label="View mode" className="btn-row">
                <button
                  type="button"
                  className={view === 'grid' ? 'secondary' : 'ghost secondary'}
                  aria-pressed={view === 'grid'}
                  onClick={() => setView('grid')}
                >
                  ▦ Grid
                </button>
                <button
                  type="button"
                  className={view === 'list' ? 'secondary' : 'ghost secondary'}
                  aria-pressed={view === 'list'}
                  onClick={() => setView('list')}
                >
                  ☰ List
                </button>
              </div>
            </div>
          </div>

          {filtered.length === 0 && (
            <EmptyState
              title="Nothing matches this filter"
              hint="Try a different filter — or render more shorts from a candidate run or batch."
            />
          )}

          {filtered.length > 0 && view === 'grid' && (
            <div className="grid-4">
              {filtered.map((s) => {
                const n = numberById.get(s.id) ?? 0;
                const thumbOk = Boolean(s.meta?.thumbnail?.path);
                const needsReview = s.review && REVIEW_STATES.review.includes(s.review.status);
                return (
                  <div
                    key={s.id}
                    className="card"
                    style={{ padding: 0, display: 'flex', flexDirection: 'column' }}
                  >
                    <Link href={`/shorts/${s.id}`} style={{ color: 'inherit', textDecoration: 'none' }}>
                      <div style={{ position: 'relative' }}>
                        {thumbOk ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img
                            src={mediaUrl(`/shorts/${s.id}/media/thumbnail`)}
                            alt={`Thumbnail for Short ${String(n).padStart(2, '0')}`}
                            loading="lazy"
                            style={{
                              width: '100%',
                              aspectRatio: '9/16',
                              objectFit: 'cover',
                              borderRadius: 'var(--radius-lg) var(--radius-lg) 0 0',
                              display: 'block',
                              background: 'var(--bg)',
                            }}
                          />
                        ) : (
                          <div
                            style={{
                              width: '100%',
                              aspectRatio: '9/16',
                              borderRadius: 'var(--radius-lg) var(--radius-lg) 0 0',
                              background: 'var(--panel-2)',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              color: 'var(--text-3)',
                              fontSize: 12,
                            }}
                          >
                            no thumbnail
                          </div>
                        )}
                        <span
                          className="mono"
                          style={{
                            position: 'absolute',
                            top: 8,
                            left: 8,
                            background: 'rgba(0,0,0,.65)',
                            color: '#fff',
                            padding: '1px 7px',
                            borderRadius: 6,
                            fontSize: 11,
                          }}
                        >
                          #{String(n).padStart(2, '0')}
                        </span>
                        {s.version && (
                          <span
                            className="mono"
                            style={{
                              position: 'absolute',
                              top: 8,
                              right: 8,
                              background: 'rgba(0,0,0,.65)',
                              color: '#fff',
                              padding: '1px 7px',
                              borderRadius: 6,
                              fontSize: 11,
                            }}
                          >
                            v{s.version.version_number}
                          </span>
                        )}
                      </div>
                    </Link>
                    <div style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 8, flex: 1 }}>
                      <div className="flex items-center gap-1" style={{ flexWrap: 'wrap' }}>
                        <Badge status={s.status} />
                        {s.review ? <Badge status={s.review.status} /> : null}
                      </div>
                      {s.error && (
                        <div className="truncate" style={{ fontSize: 11, color: 'var(--err)' }} title={s.error}>
                          {s.error}
                        </div>
                      )}
                      <div className="muted" style={{ fontSize: 11, marginTop: 'auto' }}>
                        {fmtAgo(s.created_at)}
                      </div>
                      <Link
                        className={needsReview ? 'btn' : 'btn secondary'}
                        href={`/shorts/${s.id}`}
                        style={{ justifyContent: 'center' }}
                      >
                        {needsReview ? 'Review' : s.status === 'failed' ? 'Inspect' : 'Open'}
                      </Link>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {filtered.length > 0 && view === 'list' && (
            <div className="card">
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Preview</th>
                    <th>Status</th>
                    <th>Review</th>
                    <th>Version</th>
                    <th>Captions</th>
                    <th>Created</th>
                    <th>Error</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((s) => {
                    const n = numberById.get(s.id) ?? 0;
                    const captions = s.meta?.captions;
                    const needsReview = s.review && REVIEW_STATES.review.includes(s.review.status);
                    return (
                      <tr key={s.id}>
                        <td className="mono">#{String(n).padStart(2, '0')}</td>
                        <td>
                          {s.meta?.thumbnail?.path ? (
                            // eslint-disable-next-line @next/next/no-img-element
                            <img
                              src={mediaUrl(`/shorts/${s.id}/media/thumbnail`)}
                              alt=""
                              className="thumb"
                              style={{ width: 36 }}
                              loading="lazy"
                            />
                          ) : (
                            <div className="thumb-placeholder" style={{ width: 36 }} aria-hidden>—</div>
                          )}
                        </td>
                        <td><Badge status={s.status} /></td>
                        <td>
                          {s.review ? <Badge status={s.review.status} /> : <span className="muted">not started</span>}
                        </td>
                        <td>
                          <span className={`badge ${s.version ? 'info' : 'muted'}`}>
                            v{s.version?.version_number ?? 1}
                          </span>
                        </td>
                        <td style={{ fontSize: 12 }}>
                          {captions ? (
                            <span title={`SRT: ${captions.srt_path ?? '—'}\nASS: ${captions.ass_path ?? '—'}`}>
                              {captions.caption_count ?? 0} caps · {captions.source ?? '?'}
                              {captions.word_timing_derived ? ' · words' : ''}
                            </span>
                          ) : (
                            <span className="muted">off</span>
                          )}
                        </td>
                        <td className="muted" style={{ fontSize: 12 }}>{fmtAgo(s.created_at)}</td>
                        <td style={{ fontSize: 12, maxWidth: 180 }}>
                          {s.error ? (
                            <span className="truncate" title={s.error} style={{ color: 'var(--err)', display: 'block' }}>
                              {s.error}
                            </span>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          <Link className={needsReview ? 'btn sm' : 'btn sm secondary'} href={`/shorts/${s.id}`}>
                            {needsReview ? 'Review' : 'Open'}
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}
