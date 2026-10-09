'use client';

import Link from 'next/link';
import { useState } from 'react';
import {
  api,
  fmtAgo,
  fmtClock,
  fmtDuration,
  mediaUrl,
  usePolling,
} from '@/lib/api';
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  ProgressBar,
  Stat,
  humanize,
} from '@/components/ui';

/* Shape fixed by GET /dashboard (backend mirrors this exactly). */
type Counts = {
  projects: number;
  videos: number;
  shorts: number;
  needs_review: number;
  approved: number;
  scheduled: number;
  published: number;
  failed: number;
};

type ActiveJob = {
  id: number;
  type: string;
  project_name: string | null;
  status: string;
  progress: number;
  stage: string | null;
  started_at: string | null;
  elapsed_s: number | null;
};

type RecentShort = {
  id: number;
  title: string;
  status: string;
  review_status: string | null;
  thumbnail_available: boolean;
  project_name: string;
  created_at: string | null;
  youtube_state: string | null;
};

type Activity = {
  kind: string;
  label: string;
  detail: string | null;
  at: string | null;
};

/** Connectivity verdict — only an explicit health check can make this
 *  anything but 'unknown'. Configuration existence is NOT reachability. */
type AiHealth = {
  provider: string;
  model: string | null;
  health: string; // healthy | unhealthy | unknown
  error: string | null;
  checked_at: string | null;
  latency_ms: number | null;
};

type Dashboard = {
  counts: Counts;
  active_jobs: ActiveJob[];
  recent_shorts: RecentShort[];
  recent_activity: Activity[];
  ai_health: AiHealth[];
};

const isLive = (d: Dashboard) => d.active_jobs.length > 0;

export default function DashboardPage() {
  const { data, error, loading, refresh } = usePolling<Dashboard>(
    '/dashboard',
    isLive,
    3000,
  );

  if (loading && data === null) return <Loading label="Loading dashboard…" />;
  if (error && data === null) return <ErrorState error={error} onRetry={refresh} />;
  if (!data) return null;

  const c = data.counts;
  const processing = data.active_jobs.length;
  const awaitingReview = data.recent_shorts.filter(
    (s) => s.review_status === 'needs_review' || s.review_status === 'pending_review',
  );

  return (
    <>
      <PageHeader
        title="Production overview"
        subtitle="Pipeline status across all projects"
        actions={
          <>
            <Link className="btn" href="/projects">
              New project
            </Link>
            <Link className="btn secondary" href="/shorts">
              Shorts library
            </Link>
          </>
        }
      />
      {error ? <ErrorState error={error} onRetry={refresh} /> : null}

      <div className="grid stats">
        <Stat value={c.projects} label="Projects" />
        <Stat value={c.videos} label="Source videos" />
        <Stat value={c.shorts} label="Shorts" />
        <Stat value={c.needs_review} label="Awaiting review" tone={c.needs_review > 0 ? 'warn' : undefined} />
        <Stat value={c.approved} label="Approved" tone="ok" />
        <Stat value={c.published} label="Published" tone={c.published > 0 ? 'ok' : undefined} />
        <Stat value={c.scheduled} label="Scheduled" />
        <Stat value={c.failed} label="Failed" tone={c.failed > 0 ? 'err' : undefined} />
      </div>

      <div className="section-gap">
        <Card
          title={processing > 0 ? `Active production (${processing})` : 'Active production'}
          actions={
            <Link className="btn ghost secondary" href="/jobs">
              All jobs
            </Link>
          }
        >
          {processing === 0 ? (
            <EmptyState
              title="Nothing is processing right now"
              hint="Open a project to import a video, run analysis, or find moments — queued work appears here live."
              action={
                <Link className="btn" href="/projects">
                  Go to Projects
                </Link>
              }
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              {data.active_jobs.map((j) => (
                <div
                  key={j.id}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '1fr auto',
                    gap: 10,
                    alignItems: 'center',
                    padding: '10px 12px',
                    background: 'var(--panel-2)',
                    border: '1px solid var(--border)',
                    borderRadius: 'var(--radius)',
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div className="flex items-center gap-2">
                      <strong>{humanize(j.type)}</strong>
                      <Badge status={j.status} />
                      {j.stage ? <span className="chip">{humanize(j.stage)}</span> : null}
                    </div>
                    <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                      {j.project_name ?? '—'} · running {fmtDuration(j.elapsed_s)}
                    </div>
                    <div style={{ marginTop: 8 }}>
                      <ProgressBar fraction={j.progress} />
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      {c.needs_review > 0 && (
        <div className="section-gap">
          <Card title="Awaiting review">
            {awaitingReview.length === 0 ? (
              <div className="flex items-center justify-between gap-3" style={{ flexWrap: 'wrap' }}>
                <span className="muted">
                  {c.needs_review} short{c.needs_review > 1 ? 's' : ''} waiting in the review queue.
                </span>
                <Link className="btn" href="/shorts">
                  Open review queue
                </Link>
              </div>
            ) : (
              <>
                <table>
                  <thead>
                    <tr>
                      <th>Short</th>
                      <th>Project</th>
                      <th>Review</th>
                      <th>Created</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {awaitingReview.map((s) => (
                      <tr key={s.id}>
                        <td>
                          <Link href={`/shorts/${s.id}`}>{s.title}</Link>
                        </td>
                        <td>{s.project_name}</td>
                        <td><Badge status={s.review_status ?? ''} /></td>
                        <td className="muted">{fmtAgo(s.created_at)}</td>
                        <td>
                          <Link className="btn sm secondary" href={`/shorts/${s.id}`}>
                            Review
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {c.needs_review > awaitingReview.length && (
                  <p className="hint" style={{ marginTop: 10 }}>
                    Showing the most recent {awaitingReview.length} of {c.needs_review} awaiting review.
                  </p>
                )}
              </>
            )}
          </Card>
        </div>
      )}

      <div className="grid cols-2 section-gap">
        <Card title="Recent shorts">
          {data.recent_shorts.length === 0 ? (
            <EmptyState
              title="No shorts yet"
              hint="Find moments on an analyzed source, then render a short to see it here."
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {data.recent_shorts.slice(0, 6).map((s) => (
                <Link
                  key={s.id}
                  href={`/shorts/${s.id}`}
                  style={{
                    display: 'flex',
                    gap: 12,
                    alignItems: 'center',
                    color: 'inherit',
                    textDecoration: 'none',
                    padding: 8,
                    borderRadius: 'var(--radius-sm)',
                    border: '1px solid var(--border)',
                    background: 'var(--panel-2)',
                  }}
                >
                  {s.thumbnail_available ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      className="thumb"
                      style={{ width: 40 }}
                      src={mediaUrl(`/shorts/${s.id}/media/thumbnail`)}
                      alt={`Thumbnail for ${s.title}`}
                    />
                  ) : (
                    <div className="thumb-placeholder" style={{ width: 40 }} aria-hidden>—</div>
                  )}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="truncate" style={{ fontWeight: 600 }}>{s.title}</div>
                    <div className="muted flex items-center gap-2" style={{ fontSize: 12 }}>
                      <Badge status={s.status} />
                      {s.review_status ? <Badge status={s.review_status} /> : null}
                      {s.youtube_state ? <Badge status={s.youtube_state} /> : null}
                    </div>
                  </div>
                  <span className="muted" style={{ fontSize: 11, whiteSpace: 'nowrap' }}>{fmtAgo(s.created_at)}</span>
                </Link>
              ))}
            </div>
          )}
        </Card>

        <Card title="Recent activity">
          {data.recent_activity.length === 0 ? (
            <EmptyState
              title="No activity yet"
              hint="Importing, analyzing, and rendering all show up here."
            />
          ) : (
            <ul className="scroll-list" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
              {data.recent_activity.map((a, i) => (
                <li
                  key={`${a.kind}-${a.at ?? 'now'}-${i}`}
                  style={{ padding: '8px 0', borderBottom: '1px solid var(--border)' }}
                >
                  <div className="flex items-center gap-2">
                    <Badge status={a.kind} /> <span>{a.label}</span>{' '}
                    <span className="muted" style={{ marginLeft: 'auto', fontSize: 11 }}>{fmtAgo(a.at)}</span>
                  </div>
                  {a.detail ? (
                    <div className="muted truncate" style={{ fontSize: 12 }}>{a.detail}</div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="section-gap">
        <Card title="AI provider health">
          {data.ai_health.length === 0 ? (
            <EmptyState
              title="No AI providers configured"
              hint="Configure providers via environment variables — see Settings."
              action={
                <Link className="btn secondary" href="/settings">
                  Open Settings
                </Link>
              }
            />
          ) : (
            <div className="grid-3">
              {data.ai_health.map((p) => (
                <ProviderHealthCard key={p.provider} info={p} onChanged={refresh} />
              ))}
            </div>
          )}
        </Card>
      </div>

      <p className="muted-2" style={{ marginTop: 24, fontSize: 12 }}>
        Times shown in your local timezone · Last checked: {fmtClock(new Date().toISOString())}
      </p>
    </>
  );
}

/**
 * One provider's card. Configuration (provider/model) and connectivity
 * (health) are separate facts: the badge only leaves `Unknown` after a
 * real check ran against the gateway (`POST /ai/health-check`). The button
 * disables while a check is in flight; the backend also refuses duplicate
 * concurrent checks (409), so two dashboards can't stampede the gateway.
 */
function ProviderHealthCard({ info, onChanged }: {
  info: AiHealth;
  onChanged: () => void;
}) {
  const [checking, setChecking] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const runCheck = async () => {
    setChecking(true);
    setActionError(null);
    try {
      await api('/ai/health-check', {
        method: 'POST',
        json: { provider: info.provider },
      });
    } catch (e) {
      setActionError((e as Error).message);
    } finally {
      setChecking(false);
      onChanged();
    }
  };

  const shown = checking ? 'checking' : info.health;
  return (
    <div
      style={{
        padding: '12px 14px',
        background: 'var(--panel-2)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius)',
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <strong>{info.provider}</strong>
        <Badge status={shown} label={checking ? 'Checking…' : undefined} />
      </div>
      <div className="muted mono" style={{ marginTop: 4 }}>{info.model ?? '—'}</div>
      <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
        {info.checked_at
          ? `Last check ${fmtAgo(info.checked_at)}${
              info.latency_ms !== null ? ` · ${info.latency_ms} ms` : ''}`
          : 'Never checked'}
      </div>
      {info.error && !checking ? (
        <div className="muted" style={{ fontSize: 12, marginTop: 4 }} title={info.error}>
          {info.error.split('\n')[0].slice(0, 80)}
        </div>
      ) : null}
      {actionError ? (
        <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
          {actionError}
        </div>
      ) : null}
      <button
        className="btn secondary"
        style={{ marginTop: 8 }}
        disabled={checking}
        onClick={() => void runCheck()}
      >
        {checking ? 'Checking…' : 'Check health'}
      </button>
    </div>
  );
}
