'use client';

import Link from 'next/link';
import {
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

type AiHealth = {
  provider: string;
  model: string | null;
  health: string;
  error: string | null;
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

  return (
    <>
      <PageHeader
        title="Dashboard"
        subtitle="Pipeline status across all projects"
      />
      {error ? <ErrorState error={error} onRetry={refresh} /> : null}

      <div className="grid stats">
        <Stat value={c.projects} label="Projects" />
        <Stat value={c.videos} label="Videos" />
        <Stat value={c.shorts} label="Shorts" />
        <Stat value={c.needs_review} label="Needs review" tone="warn" />
        <Stat value={c.approved} label="Approved" tone="ok" />
        <Stat value={c.scheduled} label="Scheduled" />
        <Stat value={c.published} label="Published" tone="ok" />
        <Stat value={c.failed} label="Failed" tone="err" />
      </div>

      <div className="section-gap">
        <Card title="Active processing">
          {data.active_jobs.length === 0 ? (
            <EmptyState
              title="Nothing is processing right now"
              hint="Import a video and start an analysis, or find moments on an analyzed source to queue work."
              action={
                <Link className="btn" href="/projects">
                  Go to Projects
                </Link>
              }
            />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Project</th>
                  <th>Status</th>
                  <th>Stage</th>
                  <th>Progress</th>
                  <th>Elapsed</th>
                </tr>
              </thead>
              <tbody>
                {data.active_jobs.map((j) => (
                  <tr key={j.id}>
                    <td>{humanize(j.type)}</td>
                    <td>{j.project_name ?? <span className="muted">—</span>}</td>
                    <td>
                      <Badge status={j.status} />
                    </td>
                    <td className="mono">
                      {j.stage ? humanize(j.stage) : <span className="muted">—</span>}
                    </td>
                    <td style={{ minWidth: 120 }}>
                      <ProgressBar fraction={j.progress} />
                    </td>
                    <td className="mono">{fmtDuration(j.elapsed_s)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      <div className="section-gap">
        <Card title="Recent shorts">
          {data.recent_shorts.length === 0 ? (
            <EmptyState
              title="No shorts yet"
              hint="Find moments on an analyzed source, then render a short to see it here."
            />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Thumbnail</th>
                  <th>Title</th>
                  <th>Project</th>
                  <th>Status</th>
                  <th>Review</th>
                  <th>YouTube</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_shorts.map((s) => (
                  <tr key={s.id}>
                    <td>
                      {s.thumbnail_available ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          className="thumb"
                          src={mediaUrl(`/shorts/${s.id}/media/thumbnail`)}
                          alt={`Thumbnail for ${s.title}`}
                        />
                      ) : (
                        <div className="thumb" aria-hidden />
                      )}
                    </td>
                    <td>
                      <Link href={`/shorts/${s.id}`}>{s.title}</Link>
                    </td>
                    <td>{s.project_name}</td>
                    <td>
                      <Badge status={s.status} />
                    </td>
                    <td>
                      {s.review_status ? (
                        <Badge status={s.review_status} />
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td>
                      {s.youtube_state ? (
                        <Badge status={s.youtube_state} />
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td className="muted">{fmtAgo(s.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      <div className="grid cols-2 section-gap">
        <Card title="Recent activity">
          {data.recent_activity.length === 0 ? (
            <EmptyState
              title="No activity yet"
              hint="Importing, analyzing, and rendering all show up here."
            />
          ) : (
            <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
              {data.recent_activity.map((a, i) => (
                <li
                  key={`${a.kind}-${a.at ?? 'now'}-${i}`}
                  style={{ padding: '7px 0', borderBottom: '1px solid var(--border)' }}
                >
                  <div>
                    <Badge status={a.kind} /> <span>{a.label}</span>{' '}
                    <span className="muted">· {fmtAgo(a.at)}</span>
                  </div>
                  {a.detail ? (
                    <div className="muted" style={{ fontSize: 12 }}>{a.detail}</div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="AI provider health">
          {data.ai_health.length === 0 ? (
            <EmptyState
              title="No AI providers configured"
              hint="Configure providers under AI and Models or Settings."
              action={
                <Link className="btn secondary" href="/settings">
                  Open Settings
                </Link>
              }
            />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Model</th>
                  <th>Health</th>
                </tr>
              </thead>
              <tbody>
                {data.ai_health.map((p) => (
                  <tr key={p.provider}>
                    <td>{p.provider}</td>
                    <td className="mono">{p.model ?? '—'}</td>
                    <td>
                      <Badge status={p.health} />
                      {p.error ? (
                        <div
                          className="muted"
                          style={{ fontSize: 12, marginTop: 2 }}
                          title={p.error}
                        >
                          {p.error.split('\n')[0].slice(0, 80)}
                        </div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      <p className="muted" style={{ marginTop: 24, fontSize: 12 }}>
        Times shown in your local timezone. Last checked: {fmtClock(new Date().toISOString())}
      </p>
    </>
  );
}
