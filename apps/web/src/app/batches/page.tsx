'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { Badge, Card, EmptyState, ErrorState, Loading, PageHeader, ProgressBar } from '@/components/ui';
import { api, fmtAgo, useApi } from '@/lib/api';

/* ── shapes mirrored from batch_routes.py / schemas.py ────────────────── */

type Project = { id: string; name: string; status: string };

type BatchProgress = {
  requested: number;
  selected: number;
  narrating: number;
  tts: number;
  rendering: number;
  completed: number;
  failed: number;
  cancelled: number;
  pending: number;
};

type Batch = {
  id: string;
  project_id: string;
  source_id: string;
  run_id: string;
  requested_count: number;
  status: string;
  error: string | null;
  progress: BatchProgress;
  created_at: string;
  completed_at: string | null;
};

type Source = {
  id: string;
  filename: string;
  status: string;
  duration_s: number | null;
};

type CandidateRun = {
  id: string;
  status: string;
  counts: Record<string, number> | null;
  created_at: string;
};

type BatchListResponse = { batches: Batch[] };
type BatchStartResponse = { batch: Batch; job_id: string };

const TERMINAL_BATCH = new Set(['completed', 'failed', 'cancelled', 'partial']);

/** Example payload matching BatchRequirementsSchema (POST /batches/). */
const REQUIREMENTS_PLACEHOLDER = `{
  "min_duration_s": 15,
  "max_duration_s": 60,
  "content_type": "interesting",
  "language": "en",
  "custom_instruction": "",
  "narration_preference": "any",
  "tone": "",
  "exclude": []
}`;

const doneFraction = (b: Batch) => {
  const p = b.progress;
  const done = p.completed + p.failed + p.cancelled;
  return b.requested_count > 0 ? done / b.requested_count : 0;
};

export default function BatchesPage() {
  const router = useRouter();
  const projects = useApi<Project[]>('/projects/');
  const [projectId, setProjectId] = useState('');

  const batches = useApi<BatchListResponse>(
    projectId ? `/batches/project/${encodeURIComponent(projectId)}` : null,
  );

  // New-batch form state (mirrors BatchCreate: source_id, run_id, count,
  // requirements; selection_config is left at server defaults).
  const [sourceId, setSourceId] = useState('');
  const [runId, setRunId] = useState('');
  const [count, setCount] = useState(5);
  const [reqText, setReqText] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const sources = useApi<Source[]>(
    projectId ? `/sources/project/${encodeURIComponent(projectId)}` : null,
  );
  const runs = useApi<CandidateRun[]>(
    sourceId ? `/sources/${encodeURIComponent(sourceId)}/candidate-runs` : null,
  );

  const selectedRun = (runs.data ?? []).find((r) => r.id === runId) ?? null;
  const runOk = selectedRun?.status === 'completed';

  async function createBatch() {
    setFormError(null);
    if (!projectId || !sourceId || !runId) {
      setFormError('Pick a project, a source, and a completed candidate run first.');
      return;
    }
    if (!runOk) {
      setFormError('The selected candidate run is not completed — batches can only draw from completed runs.');
      return;
    }
    if (!Number.isInteger(count) || count < 1 || count > 50) {
      setFormError('Count must be a whole number between 1 and 50.');
      return;
    }
    let requirements: Record<string, unknown> = {};
    if (reqText.trim()) {
      try {
        const parsed: unknown = JSON.parse(reqText);
        if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
          setFormError('Requirements must be a JSON object (or left empty for defaults).');
          return;
        }
        requirements = parsed as Record<string, unknown>;
      } catch (e) {
        setFormError(`Requirements JSON is invalid: ${e instanceof Error ? e.message : String(e)}`);
        return;
      }
    }
    setCreating(true);
    try {
      const res = await api<BatchStartResponse>('/batches/', {
        method: 'POST',
        json: { source_id: sourceId, run_id: runId, count, requirements },
      });
      router.push(`/batches/${res.batch.id}`);
    } catch (e) {
      setFormError(e instanceof Error ? e.message : String(e));
    } finally {
      setCreating(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Batches"
        subtitle="Generate multiple Shorts at once from one source's candidate run (diversity-aware selection)."
      />

      <Card title="Project">
        {projects.loading && <Loading label="Loading projects…" />}
        {projects.error && <ErrorState error={projects.error} onRetry={projects.refresh} />}
        {projects.data && projects.data.length === 0 && (
          <EmptyState
            title="No projects yet"
            hint="Create a project first on the Projects page, import a video, then run candidate analysis."
            action={<Link className="btn" href="/projects">Go to Projects</Link>}
          />
        )}
        {projects.data && projects.data.length > 0 && (
          <div className="field">
            <label htmlFor="batch-project">Project</label>
            <select
              id="batch-project"
              value={projectId}
              onChange={(e) => {
                setProjectId(e.target.value);
                setSourceId('');
                setRunId('');
              }}
            >
              <option value="">Select a project…</option>
              {projects.data.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
        )}
      </Card>

      {projectId && (
        <Card title="New batch">
          <div className="grid cols-2">
            <div>
              <div className="field">
                <label htmlFor="batch-source">Source video</label>
                <select
                  id="batch-source"
                  value={sourceId}
                  onChange={(e) => {
                    setSourceId(e.target.value);
                    setRunId('');
                  }}
                >
                  <option value="">Select a source…</option>
                  {(sources.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>{s.filename}</option>
                  ))}
                </select>
                {sources.loading && <div className="hint">Loading sources…</div>}
                {sources.error && <ErrorState error={sources.error} onRetry={sources.refresh} />}
                {sources.data?.length === 0 && (
                  <div className="hint">This project has no sources yet — import one on its project page.</div>
                )}
              </div>
              <div className="field">
                <label htmlFor="batch-run">Candidate run (must be completed)</label>
                <select
                  id="batch-run"
                  value={runId}
                  disabled={!sourceId}
                  onChange={(e) => setRunId(e.target.value)}
                >
                  <option value="">{sourceId ? 'Select a run…' : 'Pick a source first'}</option>
                  {(runs.data ?? []).map((r) => (
                    <option
                      key={r.id}
                      value={r.id}
                      disabled={r.status !== 'completed'}
                      title={r.status !== 'completed' ? 'Only completed runs can seed a batch' : undefined}
                    >
                      {r.id.slice(0, 8)}… — {r.status} · {r.created_at ? fmtAgo(r.created_at) : ''}
                    </option>
                  ))}
                </select>
                {runs.loading && <div className="hint">Loading runs…</div>}
                {runs.error && <ErrorState error={runs.error} onRetry={runs.refresh} />}
                {runs.data?.length === 0 && sourceId && (
                  <div className="hint">No candidate runs for this source — run “Find moments” on the project page first.</div>
                )}
              </div>
            </div>
            <div>
              <div className="field">
                <label htmlFor="batch-count">Number of Shorts (1–50)</label>
                <input
                  id="batch-count"
                  type="number"
                  min={1}
                  max={50}
                  value={count}
                  onChange={(e) => setCount(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="batch-req">Requirements (optional JSON — empty uses server defaults)</label>
                <textarea
                  id="batch-req"
                  value={reqText}
                  onChange={(e) => setReqText(e.target.value)}
                  placeholder={REQUIREMENTS_PLACEHOLDER}
                />
                <div className="hint">
                  Keys: min_duration_s, max_duration_s, content_type, language, custom_instruction,
                  narration_preference (any | narrated | original_audio), tone, exclude.
                </div>
              </div>
            </div>
          </div>
          {formError && <ErrorState error={{ message: formError }} />}
          <div className="btn-row">
            <button
              onClick={() => void createBatch()}
              disabled={creating || !projectId || !sourceId || !runId}
              title={
                !projectId
                  ? 'Select a project first'
                  : !sourceId
                    ? 'Select a source video first'
                    : !runId
                      ? 'Select a completed candidate run first'
                      : !runOk
                        ? 'Selected run is not completed'
                        : 'Create the batch and start generation'
              }
            >
              {creating ? 'Creating…' : 'Create batch'}
            </button>
          </div>
        </Card>
      )}

      {projectId && (
        <div className="section-gap">
          <h2>Batches</h2>
          <ErrorState error={batches.error} onRetry={batches.refresh} />
          {batches.loading && <Loading label="Loading batches…" />}
          {batches.data && batches.data.batches.length === 0 && (
            <EmptyState
              title="No batches for this project"
              hint="Use the form above to generate several Shorts at once from one candidate run."
            />
          )}
          {batches.data && batches.data.batches.length > 0 && (
            <div className="card">
              <table>
                <thead>
                  <tr>
                    <th>Batch</th>
                    <th>Status</th>
                    <th>Requested</th>
                    <th>Selected</th>
                    <th>Completed</th>
                    <th>Failed</th>
                    <th>Progress</th>
                    <th>Created</th>
                  </tr>
                </thead>
                <tbody>
                  {batches.data.batches.map((b) => (
                    <tr key={b.id}>
                      <td>
                        <Link href={`/batches/${b.id}`} title={b.id}>
                          {b.id.slice(0, 8)}…
                        </Link>
                        {b.error && (
                          <div className="muted" style={{ maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={b.error}>
                            {b.error}
                          </div>
                        )}
                      </td>
                      <td><Badge status={b.status} /></td>
                      <td>{b.requested_count}</td>
                      <td>{b.progress.selected}</td>
                      <td>{b.progress.completed}</td>
                      <td>
                        <span className={b.progress.failed > 0 ? 'value err' : undefined} style={b.progress.failed > 0 ? { color: 'var(--err)' } : undefined}>
                          {b.progress.failed}
                        </span>
                      </td>
                      <td>
                        <ProgressBar fraction={doneFraction(b)} />
                        {!TERMINAL_BATCH.has(b.status) && <span className="muted" style={{ fontSize: 12 }}> running…</span>}
                      </td>
                      <td className="muted">{fmtAgo(b.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </>
  );
}
