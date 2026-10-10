'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { Badge, Card, EmptyState, ErrorState, Loading, PageHeader, ProgressBar } from '@/components/ui';
import {
  GenerateConfigFields,
  useGenerateConfigForm,
} from '@/components/generate-config';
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

/* Defaults mirror BatchRequirementsSchema / ScoringWeights on the backend. */
const SIGNAL_WEIGHTS = [
  { key: 'hook_strength', label: 'Hook strength' },
  { key: 'visual_interest', label: 'Visual interest' },
  { key: 'audio_clarity', label: 'Audio clarity' },
  { key: 'context_completeness', label: 'Context completeness' },
  { key: 'novelty', label: 'Novelty' },
  { key: 'narration_fit', label: 'Narration fit' },
  { key: 'duration_fit', label: 'Duration fit' },
] as const;

const DEFAULT_WEIGHTS: Record<string, number> = {
  hook_strength: 0.25,
  visual_interest: 0.10,
  audio_clarity: 0.10,
  context_completeness: 0.15,
  novelty: 0.10,
  narration_fit: 0.05,
  duration_fit: 0.25,
};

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

  // New-batch form state (mirrors BatchCreate + BatchRequirementsSchema;
  // selection_config is left at server defaults).
  const [sourceId, setSourceId] = useState('');
  const [runId, setRunId] = useState('');
  const [count, setCount] = useState(5);
  const [minDur, setMinDur] = useState(15);
  const [maxDur, setMaxDur] = useState(60);
  const [introSkip, setIntroSkip] = useState(0);
  const [outroSkip, setOutroSkip] = useState(0);
  const [contentType, setContentType] = useState('interesting');
  const [language, setLanguage] = useState('en');
  const [tone, setTone] = useState('');
  const [customInstruction, setCustomInstruction] = useState('');
  const [narrationPref, setNarrationPref] = useState<'any' | 'narrated' | 'original_audio'>('any');
  const [excludeText, setExcludeText] = useState('');
  const [weights, setWeights] = useState<Record<string, number>>({ ...DEFAULT_WEIGHTS });
  const [showWeights, setShowWeights] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  // Shared Generate Short configuration (style / narration / audio /
  // options) — same form and semantics as single-Short generation.
  // Duration, tone and custom instruction stay in the batch requirements
  // fields above, so those are skipped here.
  const genForm = useGenerateConfigForm();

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
    // Client-side mirror of the backend validators (the backend stays
    // authoritative — this only gives instant feedback before POST).
    if (!(minDur > 0) || !(maxDur > 0) || minDur >= maxDur) {
      setFormError(`Duration range invalid: min_duration (${minDur}) must be > 0 and less than max_duration (${maxDur}).`);
      return;
    }
    if (language.trim().length < 2 || language.trim().length > 10) {
      setFormError('Language must be 2–10 characters (e.g. "en").');
      return;
    }
    for (const { key, label } of SIGNAL_WEIGHTS) {
      const w = weights[key];
      if (!Number.isFinite(w) || w < 0 || w > 10) {
        setFormError(`${label} weight must be between 0 and 10.`);
        return;
      }
    }
    if (genForm.error) {
      setFormError(genForm.error);
      return;
    }
    const requirements: Record<string, unknown> = {
      min_duration_s: minDur,
      max_duration_s: maxDur,
      intro_skip_s: introSkip,
      outro_skip_s: outroSkip,
      content_type: contentType,
      language: language.trim(),
      custom_instruction: customInstruction,
      narration_preference: narrationPref,
      tone,
      exclude: excludeText.split(',').map((s) => s.trim()).filter(Boolean),
      scoring_weights: { ...weights },
    };
    const config = genForm.build({ skipDuration: true, skipScript: true });
    setCreating(true);
    try {
      const res = await api<BatchStartResponse>('/batches/', {
        method: 'POST',
        json: {
          source_id: sourceId,
          run_id: runId,
          count,
          requirements,
          ...(config ? { config } : {}),
        },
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
            </div>
          </div>

          {/* Requirements form — typed fields mirroring BatchRequirementsSchema */}
          <div className="grid cols-2">
            <div className="field">
              <label htmlFor="batch-min-dur">Min duration (s)</label>
              <input id="batch-min-dur" type="number" min={1} max={599} step={1}
                value={minDur} onChange={(e) => setMinDur(Number(e.target.value))} />
            </div>
            <div className="field">
              <label htmlFor="batch-max-dur">Max duration (s)</label>
              <input id="batch-max-dur" type="number" min={2} max={600} step={1}
                value={maxDur} onChange={(e) => setMaxDur(Number(e.target.value))} />
              {minDur >= maxDur && (
                <div className="hint" style={{ color: 'var(--err)' }}>
                  Min must be less than max — pick a valid range before submitting.
                </div>
              )}
            </div>
            <div className="field">
              <label htmlFor="batch-intro-skip">Skip intro / opening (s)</label>
              <input id="batch-intro-skip" type="number" min={0} max={600} step={5}
                value={introSkip} onChange={(e) => setIntroSkip(Math.max(0, Number(e.target.value) || 0))} />
              <div className="hint">Skip opening theme & credits from moment discovery.</div>
            </div>
            <div className="field">
              <label htmlFor="batch-outro-skip">Skip outro / credits (s)</label>
              <input id="batch-outro-skip" type="number" min={0} max={600} step={5}
                value={outroSkip} onChange={(e) => setOutroSkip(Math.max(0, Number(e.target.value) || 0))} />
              <div className="hint">Skip ending credits & preview from moment discovery.</div>
            </div>
            <div className="field">
              <label htmlFor="batch-content-type">Content type</label>
              <input id="batch-content-type" type="text" value={contentType}
                onChange={(e) => setContentType(e.target.value)}
                placeholder="interesting" />
            </div>
            <div className="field">
              <label htmlFor="batch-language">Language</label>
              <input id="batch-language" type="text" value={language}
                onChange={(e) => setLanguage(e.target.value)} placeholder="en" />
            </div>
            <div className="field">
              <label htmlFor="batch-tone">Tone (optional)</label>
              <input id="batch-tone" type="text" value={tone}
                onChange={(e) => setTone(e.target.value)} placeholder="e.g. energetic, calm" />
            </div>
            <div className="field">
              <label htmlFor="batch-narration-pref">Narration preference</label>
              <select id="batch-narration-pref" value={narrationPref}
                onChange={(e) => setNarrationPref(e.target.value as typeof narrationPref)}>
                <option value="any">Any</option>
                <option value="narrated">Narrated only</option>
                <option value="original_audio">Original audio only</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="batch-custom-instruction">Custom instruction (optional)</label>
              <textarea id="batch-custom-instruction" value={customInstruction}
                onChange={(e) => setCustomInstruction(e.target.value)}
                placeholder="Extra guidance for narration, e.g. focus on actionable tips"
                rows={2} />
            </div>
            <div className="field">
              <label htmlFor="batch-exclude">Exclude (comma-separated topics to avoid)</label>
              <input id="batch-exclude" type="text" value={excludeText}
                onChange={(e) => setExcludeText(e.target.value)}
                placeholder="politics, sponsored segment" />
            </div>
          </div>

          {/* Shared Generate Short configuration — identical to the
              single-Short form (style, voice, speed, audio balance,
              options). Only changed values are sent to the server. */}
          <h3 style={{ margin: '16px 0 4px' }}>Generation configuration</h3>
          <div className="hint" style={{ marginBottom: 8 }}>
            Duration, tone and custom instruction above take precedence —
            everything here applies to every Short in the batch.
          </div>
          {genForm.optionsLoading && <div className="hint">Loading generation options…</div>}
          <GenerateConfigFields
            form={genForm.form}
            onChange={genForm.setForm}
            options={genForm.options}
            showDuration={false}
            showScriptFields={false}
          />

          <div className="field">
            <button
              type="button"
              className="secondary"
              onClick={() => setShowWeights((s) => !s)}
              title="Relative weights used to rank candidate moments; defaults match historical scoring"
            >
              {showWeights ? 'Hide scoring weights' : 'Advanced: scoring weights'}
            </button>
            {showWeights && (
              <>
                <div className="grid cols-2" style={{ marginTop: 8 }}>
                  {SIGNAL_WEIGHTS.map(({ key, label }) => (
                    <div className="field" key={key}>
                      <label htmlFor={`batch-weight-${key}`}>{label} weight (0–10)</label>
                      <input
                        id={`batch-weight-${key}`}
                        type="number"
                        min={0}
                        max={10}
                        step={0.05}
                        value={weights[key]}
                        onChange={(e) =>
                          setWeights((w) => ({ ...w, [key]: Number(e.target.value) }))}
                      />
                    </div>
                  ))}
                  <div className="field">
                    <label htmlFor="batch-weight-reset">
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => setWeights({ ...DEFAULT_WEIGHTS })}
                      >
                        Reset to defaults
                      </button>
                    </label>
                  </div>
                </div>
                <div className="hint">
                  All-zero weights are rejected by the server; defaults preserve the original
                  candidate ranking.
                </div>
              </>
            )}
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
                        <Link href={`/batches/${b.id}`} title={b.id} style={{ fontWeight: 600 }}>
                          Batch of {b.requested_count} Short{b.requested_count !== 1 ? 's' : ''}
                        </Link>
                        {b.error && (
                          <div className="muted truncate" style={{ maxWidth: 260, fontSize: 12 }} title={b.error}>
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
