'use client';

import Link from 'next/link';
import { useState } from 'react';
import { api, fmtClock, useApi, usePolling } from '@/lib/api';
import {
  ActionButton,
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  ProgressBar,
  humanize,
} from '@/components/ui';

type Job = {
  id: string;
  project_id: string | null;
  type: string;
  status: string;
  progress: number;
  attempt: number;
  max_attempts: number;
  worker_id: string | null;
  cancel_requested: boolean;
  error: string | null;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
};

type QueueStatus = {
  running_job_id: string | null;
  queued_count: number;
};

type Project = { id: string; name: string };

type Filter = 'all' | 'active' | 'finished';

const ACTIVE = new Set(['PENDING', 'RUNNING', 'RETRYING']);
const CANCELLABLE = new Set(['PENDING', 'RUNNING']);

const jobsAreLive = (jobs: Job[]) => jobs.some((j) => ACTIVE.has(j.status));
const queueIsLive = (q: QueueStatus) =>
  q.queued_count > 0 || q.running_job_id !== null;

/** First line only, truncated — never show raw tracebacks. */
function sanitizeError(err: string | null): string {
  if (!err) return '';
  const first = err.split('\n')[0].trim();
  return first.length > 160 ? `${first.slice(0, 160)}…` : first;
}

export default function JobsPage() {
  const {
    data: jobs,
    error,
    loading,
    refresh,
  } = usePolling<Job[]>('/jobs/', jobsAreLive, 3000);
  const { data: queue } = usePolling<QueueStatus>(
    '/jobs/status/queue',
    queueIsLive,
    3000,
  );
  const { data: projects } = useApi<Project[]>('/projects/');
  const [filter, setFilter] = useState<Filter>('all');

  const all = jobs ?? [];
  const projectNames = new Map((projects ?? []).map((p) => [p.id, p.name]));
  const filtered =
    filter === 'active'
      ? all.filter((j) => ACTIVE.has(j.status))
      : filter === 'finished'
      ? all.filter((j) => !ACTIVE.has(j.status))
      : all;

  const counts = {
    all: all.length,
    active: all.filter((j) => ACTIVE.has(j.status)).length,
    finished: all.filter((j) => !ACTIVE.has(j.status)).length,
  };

  if (loading && jobs === null) return <Loading label="Loading jobs…" />;
  if (error && jobs === null) return <ErrorState error={error} onRetry={refresh} />;

  return (
    <>
      <PageHeader
        title="Jobs"
        subtitle="Background work: analysis, candidate runs and short rendering"
        actions={<button className="secondary" onClick={() => void refresh()}>Refresh</button>}
      />

      {error ? <ErrorState error={error} onRetry={refresh} /> : null}

      <Card title="Queue">
        {queue ? (
          <p style={{ margin: 0 }}>
            {queue.queued_count > 0 || queue.running_job_id ? (
              <>
                {queue.running_job_id ? (
                  <>
                    Running:{' '}
                    <span className="mono">
                      {queue.running_job_id.slice(0, 8)}…
                    </span>{' '}
                    ·{' '}
                  </>
                ) : null}
                {queue.queued_count} job{queue.queued_count !== 1 ? 's' : ''}{' '}
                queued
              </>
            ) : (
              <span className="muted">Queue is idle — nothing running or waiting.</span>
            )}
          </p>
        ) : (
          <span className="muted">Queue status unavailable.</span>
        )}
      </Card>

      <div className="section-gap">
        <div className="btn-row" role="group" aria-label="Filter jobs">
          {(['all', 'active', 'finished'] as const).map((f) => (
            <button
              key={f}
              className={filter === f ? undefined : 'secondary'}
              aria-pressed={filter === f}
              onClick={() => setFilter(f)}
            >
              {humanize(f)} ({counts[f]})
            </button>
          ))}
        </div>
      </div>

      <div className="section-gap">
        {filtered.length === 0 ? (
          <EmptyState
            title={
              filter === 'active'
                ? 'No active jobs'
                : filter === 'finished'
                ? 'No finished jobs'
                : 'No jobs yet'
            }
            hint={
              all.length === 0
                ? 'Import a video into a project and start an analysis — jobs show up here.'
                : filter === 'active'
                ? 'Nothing is processing right now.'
                : 'Finished jobs will appear here.'
            }
          />
        ) : (
          <div className="overflow-x-auto rounded-xl border border-[var(--border)] bg-[var(--panel)]">
            <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Type</th>
                <th>Project</th>
                <th>Status</th>
                <th>Progress</th>
                <th>Attempt</th>
                <th>Created</th>
                <th>Started</th>
                <th>Finished</th>
                <th>Error</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((j) => (
                <tr key={j.id}>
                  <td className="mono" title={j.id}>
                    {j.id.slice(0, 8)}…
                  </td>
                  <td>{humanize(j.type)}</td>
                  <td>
                    {j.project_id ? (
                      <Link href={`/projects/${j.project_id}`}>
                        {projectNames.get(j.project_id) ?? (
                          <span className="mono">{j.project_id.slice(0, 8)}…</span>
                        )}
                      </Link>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td>
                    <Badge status={j.status} />
                    {j.cancel_requested ? (
                      <div className="muted" style={{ fontSize: 11 }}>
                        cancel requested
                      </div>
                    ) : null}
                  </td>
                  <td style={{ minWidth: 110 }}>
                    <ProgressBar fraction={j.progress ?? 0} />
                    <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                      {Math.round((j.progress ?? 0) * 100)}%
                    </div>
                  </td>
                  <td className="mono">
                    {j.attempt}/{j.max_attempts}
                  </td>
                  <td className="muted">{fmtClock(j.created_at)}</td>
                  <td className="muted">{fmtClock(j.started_at)}</td>
                  <td className="muted">{fmtClock(j.finished_at)}</td>
                  <td
                    className="muted"
                    style={{
                      maxWidth: 220,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                    title={j.error ?? undefined}
                  >
                    {sanitizeError(j.error) || '—'}
                  </td>
                  <td>
                    {CANCELLABLE.has(j.status) ? (
                      <ActionButton
                        variant="danger"
                        onClick={async () => {
                          await api(`/jobs/${j.id}/cancel`, { method: 'POST' });
                          await refresh();
                        }}
                        title="Request cancellation of this job"
                      >
                        Cancel
                      </ActionButton>
                    ) : ACTIVE.has(j.status) ? (
                      <span className="muted" title="The backend allows cancel only for PENDING or RUNNING jobs">
                        —
                      </span>
                    ) : (
                      <span className="muted" title="Finished jobs cannot be cancelled or retried from here">
                        —
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
    </>
  );
}
