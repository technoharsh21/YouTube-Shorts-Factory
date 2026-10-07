'use client';

import Link from 'next/link';
import { useState } from 'react';

import { Badge, EmptyState, ErrorState, Loading, PageHeader } from '@/components/ui';
import { mediaUrl, useApi, usePolling } from '@/lib/api';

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

export default function ShortsPage() {
  const projects = useApi<Project[]>('/projects/');
  const [projectId, setProjectId] = useState('');

  // Data flow preserved from the previous page: GET /shorts/?project_id=…,
  // re-polled every 2 s while any short is non-terminal.
  const shorts = usePolling<Short[]>(
    projectId ? `/shorts/?project_id=${encodeURIComponent(projectId)}` : null,
    (list) => list.some((s) => !TERMINAL.includes(s.status)),
    2000,
  );

  return (
    <>
      <PageHeader
        title="Shorts"
        subtitle="Every short rendered for the selected project — status, review, versions, captions, thumbnails."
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

      {shorts.data && shorts.data.length > 0 && (
        <div className="card">
          <table>
            <thead>
              <tr>
                <th>Preview</th>
                <th>Short</th>
                <th>Status</th>
                <th>Review</th>
                <th>Version</th>
                <th>Validation</th>
                <th>Captions</th>
                <th>Error</th>
              </tr>
            </thead>
            <tbody>
              {shorts.data.map((s) => {
                const origin = (s.narration as { origin?: string } | null)?.origin;
                const validation = s.meta?.validation;
                const captions = s.meta?.captions;
                const thumb = s.meta?.thumbnail;

                return (
                  <tr key={s.id}>
                    <td>
                      {thumb?.path ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          src={mediaUrl(`/shorts/${s.id}/media/thumbnail`)}
                          alt=""
                          className="thumb"
                          loading="lazy"
                        />
                      ) : (
                        <div
                          className="thumb"
                          aria-hidden
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: 'var(--muted)',
                            fontSize: 11,
                          }}
                        >
                          no thumb
                        </div>
                      )}
                    </td>
                    <td>
                      <Link href={`/shorts/${s.id}`} title={s.id}>
                        {s.id.slice(0, 8)}…
                      </Link>
                      {origin && (
                        <div className="muted" style={{ fontSize: 11 }}>
                          narration: {origin}
                        </div>
                      )}
                      {s.output_path && (
                        <div
                          className="muted mono"
                          style={{
                            fontSize: 11,
                            maxWidth: 220,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                          title={s.output_path}
                        >
                          {s.output_path.split('/').pop()}
                        </div>
                      )}
                    </td>
                    <td><Badge status={s.status} /></td>
                    <td>
                      {s.review ? <Badge status={s.review.status} /> : <span className="muted">—</span>}
                    </td>
                    <td>
                      <span className={`badge ${s.version ? 'info' : 'muted'}`}>
                        v{s.version?.version_number ?? 1}
                      </span>
                    </td>
                    <td>
                      {validation ? (
                        <span
                          className="badge ok"
                          title={Object.entries(validation)
                            .map(([k, v]) => `${k}: ${String(v)}`)
                            .join('\n')}
                          style={{
                            maxWidth: 150,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                            display: 'inline-block',
                          }}
                        >
                          {String(validation.dimensions ?? 'validated')}
                          {validation.codec ? ` · ${String(validation.codec)}` : ''}
                        </span>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td style={{ fontSize: 12 }}>
                      {captions ? (
                        <span
                          className="mono"
                          title={`SRT: ${captions.srt_path ?? '—'}\nASS: ${captions.ass_path ?? '—'}`}
                          style={{
                            display: 'block',
                            maxWidth: 180,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {captions.caption_count ?? 0} caps · {captions.source ?? '?'}
                          {captions.word_timing_derived ? ' · words' : ''}
                        </span>
                      ) : (
                        <span className="muted">off</span>
                      )}
                    </td>
                    <td style={{ fontSize: 12, maxWidth: 200 }}>
                      {s.error ? (
                        <span
                          title={s.error}
                          style={{
                            color: 'var(--err)',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                            display: 'block',
                            maxWidth: '100%',
                          }}
                        >
                          {s.error}
                        </span>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
