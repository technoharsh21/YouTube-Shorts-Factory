'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import {
  ApiError,
  api,
  fmtBytes,
  fmtClock,
  uploadErrorMessage,
  uploadWithProgress,
  useApi,
} from '@/lib/api';
import {
  ActionButton,
  Badge,
  Chip,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  ProgressBar,
  humanize,
} from '@/components/ui';
import {
  GenerateShortModal,
  type GenerationConfig,
  type RecapSettings,
} from '@/components/generate-config';
import { ProductionPackModal } from '@/components/production-pack-modal';
import {
  SubtitlePickerModal,
  subtitleNote,
  type StoredSelection,
} from '@/components/subtitle-picker';

/** "source.validate" → "Source Validate" */
function fmtStage(stage: string): string {
  return humanize(stage.replace(/[._]+/g, ' '));
}

/* ── API types (mirroring live API responses) ──────────────────────────── */

type Source = {
  id: string;
  project_id: string;
  filename: string;
  storage_path: string;
  sha256: string | null;
  size_bytes: number | null;
  duration_s: number | null;
  status: string;
  media_info: Record<string, unknown>;
  /** Persisted transcript-source choice ({} until chosen). */
  subtitle_selection?: StoredSelection | Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

type Stage = {
  stage: string;
  job_id: string | null;
  status: string | null;
  progress: number;
  error: string | null;
  output: Record<string, unknown>;
};

type Analysis = {
  source_id: string;
  source_status: string;
  stages: Stage[];
  artifacts: { id: string; kind: string; size_bytes: number | null }[];
};

type CandidateRun = {
  id: string;
  source_id: string;
  status: string;
  requirements: Record<string, unknown>;
  counts: Record<string, number> | null;
  error: string | null;
  created_at: string;
};

type Candidate = {
  id: string;
  start_s: number;
  end_s: number;
  duration_s: number;
  text: string;
  status: string;
  ai_evaluation: Record<string, unknown> | null;
  final_score: number | null;
  rank: number | null;
  rejection_reason: string | null;
};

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

type ShortSummary = {
  id: string;
  status: string;
  review: { status: string } | null;
};

type Publishable = { publishable: boolean; reasons: string[] };

type Batch = {
  id: string;
  project_id: string;
  source_id: string;
  run_id: string;
  requested_count: number;
  requirements: Record<string, unknown>;
  status: string;
  error: string | null;
  progress: BatchProgress;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
};

/* ── Constants ─────────────────────────────────────────────────────────── */

const RUN_DONE = new Set(['completed', 'failed', 'cancelled']);
const SELECTABLE = new Set(['selected', 'ranked']);

/* ── Workflow steps ─────────────────────────────────────────────────────── */

type StepState = 'done' | 'current' | 'todo';

function deriveSteps(
  sources: Source[],
  analysisDone: boolean,
  analysisRunning: boolean,
  hasCandidates: boolean,
  batches: Batch[],
  shorts: ShortSummary[],
  publishableShortIds: Set<string>,
): { label: string; state: StepState; detail?: string }[] {
  const hasSources = sources.length > 0;

  const importState: StepState = hasSources ? 'done' : 'todo';

  let analyzeState: StepState = 'todo';
  let analyzeDetail: string | undefined;
  if (!hasSources) {
    analyzeState = 'todo';
    analyzeDetail = 'Import a video first';
  } else if (analysisRunning) {
    analyzeState = 'current';
    analyzeDetail = 'Analysis in progress…';
  } else if (analysisDone) {
    analyzeState = 'done';
  } else {
    analyzeState = 'current';
    analyzeDetail = 'Run analysis on your imported video';
  }

  let momentsState: StepState = 'todo';
  let momentsDetail: string | undefined;
  if (!hasSources) {
    momentsDetail = 'Import a video first';
  } else if (!analysisDone) {
    momentsDetail = 'Complete analysis first';
  } else if (hasCandidates) {
    momentsState = 'done';
  } else {
    momentsState = 'current';
    momentsDetail = 'Run "Find moments" on your analyzed source';
  }

  // Batch: any completed batch is done; any active batch (or a run with
  // ranked candidates ready) is the current step.
  const BATCH_ACTIVE = new Set(['pending', 'selecting', 'running']);
  let batchState: StepState = 'todo';
  let batchDetail: string | undefined;
  if (batches.some((b) => b.status === 'completed')) {
    batchState = 'done';
  } else if (batches.some((b) => BATCH_ACTIVE.has(b.status))) {
    batchState = 'current';
    batchDetail = 'Batch in progress…';
  } else if (batches.length > 0) {
    batchState = 'current';
    batchDetail = 'Batch failed or cancelled — inspect the batch';
  } else if (hasCandidates) {
    batchState = 'current';
    batchDetail = 'Run "Generate Shorts (Batch)" or render a candidate';
  } else {
    batchDetail = 'Find moments first';
  }

  // Review: driven by the real review records (server state).
  const reviewed = shorts.filter(
    (s) => s.review != null && s.review.status === 'approved',
  );
  const inReview = shorts.filter(
    (s) =>
      s.review != null &&
      ['reviewing', 'needs_changes', 'ready_for_review'].includes(
        s.review.status,
      ),
  );
  const shortsExist = shorts.length > 0;
  let reviewState: StepState = 'todo';
  let reviewDetail: string | undefined;
  if (reviewed.length > 0) {
    reviewState = 'done';
  } else if (inReview.length > 0) {
    reviewState = 'current';
    reviewDetail = `${inReview.length} short${inReview.length !== 1 ? 's' : ''} awaiting review`;
  } else if (shortsExist) {
    reviewState = 'current';
    reviewDetail = 'Open a Short to start its review';
  } else if (batchState === 'done' || batchState === 'current') {
    reviewDetail = 'Render a Short first';
  }

  // Publish: the server-authoritative publishable gate per Short
  // (completed + approved + newest version + MP4 exists).
  let publishState: StepState = 'todo';
  let publishDetail: string | undefined;
  if (publishableShortIds.size > 0) {
    publishState = 'done';
    publishDetail = `${publishableShortIds.size} ready to publish`;
  } else if (reviewed.length > 0) {
    publishState = 'current';
    publishDetail = 'Approved — check the Short page for publish blockers';
  } else {
    publishDetail = 'Approve a Short in review first';
  }

  return [
    { label: 'Import', state: importState },
    { label: 'Analyze', state: analyzeState, detail: analyzeDetail },
    { label: 'Find moments', state: momentsState, detail: momentsDetail },
    { label: 'Create Shorts', state: batchState, detail: batchDetail },
    { label: 'Review', state: reviewState, detail: reviewDetail },
    { label: 'Publish', state: publishState, detail: publishDetail },
  ];
}

/* ── Main component ────────────────────────────────────────────────────── */

export default function ProjectDetailClient({ projectId }: { projectId: string }) {
  const { data: sources, error, loading, refresh } =
    useApi<Source[]>(`/sources/project/${projectId}`);

  const [analyses, setAnalyses] = useState<Record<string, Analysis>>({});
  const [runs, setRuns] = useState<Record<string, CandidateRun[]>>({});
  const [candidates, setCandidates] = useState<Record<string, Candidate[]>>({});
  const router = useRouter();
  const [batches, setBatches] = useState<Batch[]>([]);
  const [shorts, setShorts] = useState<ShortSummary[]>([]);
  const [publishableIds, setPublishableIds] = useState<Set<string>>(new Set());
  const [actionError, setActionError] = useState<string | null>(null);
  const [batchError, setBatchError] = useState<string | null>(null);
  // Which "Generate Short" configuration form is open (null = closed).
  const [genFor, setGenFor] = useState<
    | { kind: 'short'; candidate: Candidate; sourceId: string }
    | { kind: 'recap'; sourceId: string }
    | null
  >(null);
  const [packFor, setPackFor] = useState<{ sourceId: string; filename?: string } | null>(null);
  const [genBusy, setGenBusy] = useState(false);
  // Transcript-source picker open for a source (analyze gate 409).
  const [subFor, setSubFor] = useState<{ sourceId: string } | null>(null);
  const [picked, setPicked] = useState<File | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{
    sent: number;
    total: number;
  } | null>(null);
  const [uploadStage, setUploadStage] = useState<
    'idle' | 'uploading' | 'processing'
  >('idle');
  const [dragOver, setDragOver] = useState(false);
  const maxUploadBytes = useApi<{ max_upload_bytes?: number } | null>(
    '/health',
  );
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  /* Load analysis + runs + candidates whenever sources change */
  useEffect(() => {
    if (!sources) return;
    void (async () => {
      const [aRes, rRes] = await Promise.all([
        Promise.allSettled(
          sources.map((s) =>
            api<Analysis>(`/sources/${s.id}/analysis`).then((a) => [s.id, a] as const),
          ),
        ),
        Promise.allSettled(
          sources.map((s) =>
            api<CandidateRun[]>(`/sources/${s.id}/candidate-runs`).then((r) => [s.id, r] as const),
          ),
        ),
      ]);

      const aMap: Record<string, Analysis> = {};
      for (const e of aRes) {
        if (e.status === 'fulfilled') aMap[e.value[0]] = e.value[1];
      }
      setAnalyses(aMap);

      const rMap: Record<string, CandidateRun[]> = {};
      for (const e of rRes) {
        if (e.status === 'fulfilled') rMap[e.value[0]] = e.value[1];
      }
      setRuns(rMap);

      // Load ranked candidates for completed runs
      const completed = Object.values(rMap)
        .flat()
        .filter((r) => r.status === 'completed');

      const cEntries = await Promise.allSettled(
        completed.map((r) =>
          api<Candidate[]>(`/candidate-runs/${r.id}/candidates`).then(
            (c) => [r.id, c] as const,
          ),
        ),
      );
      const cMap: Record<string, Candidate[]> = {};
      for (const e of cEntries) {
        if (e.status === 'fulfilled') cMap[e.value[0]] = e.value[1];
      }
      setCandidates(cMap);
    })();
  }, [sources]);

  /* Load batches + shorts once */
  useEffect(() => {
    void (async () => {
      try {
        const [batchData, shortsData] = await Promise.allSettled([
          api<{ batches: Batch[] }>(`/batches/project/${projectId}`),
          api<ShortSummary[]>(`/shorts/?project_id=${projectId}`),
        ]);
        if (batchData.status === 'fulfilled') {
          setBatches(batchData.value.batches ?? []);
        }
        if (shortsData.status === 'fulfilled') {
          setShorts(shortsData.value ?? []);
          // Resolve publishability for each short in parallel.
          const ps = await Promise.allSettled(
            (shortsData.value ?? []).map((s) =>
              api<Publishable>(`/shorts/${s.id}/publishable`).then(
                (r) => (r.publishable ? s.id : null),
              ),
            ),
          );
          setPublishableIds(
            new Set(
              ps.flatMap(
                (r) =>
                  r.status === 'fulfilled' && r.value != null
                    ? [r.value]
                    : [],
              ),
            ),
          );
        }
      } catch {
        setBatches([]);
        setShorts([]);
      }
    })();
  }, [projectId]);

  /* 2-second polling while any analysis stage or candidate run is active.
     refresh() re-fetches sources; the [sources] effect above then reloads
     analyses / runs / candidates. Stops when everything is terminal. */
  useEffect(() => {
    const SHORT_DONE = new Set(['completed', 'failed', 'cancelled']);
    const active =
      Object.values(analyses).some((a) =>
        Array.isArray(a?.stages) && a.stages.some((s) => s?.status === 'PENDING' || s?.status === 'RUNNING'),
      ) ||
      Object.values(runs).some((rs) => Array.isArray(rs) && rs.some((r) => r && !RUN_DONE.has(r.status))) ||
      batches.some((b) => !SHORT_DONE.has(b.status)) ||
      shorts.some((s) => !SHORT_DONE.has(s.status));
    if (!active) return;
    const t = setInterval(() => void refresh(), 2000);
    return () => clearInterval(t);
  }, [analyses, runs, batches, shorts, refresh]);

  /* ── Actions ─────────────────────────────────────────────────────────── */

  async function uploadPicked() {
    if (!picked) return;
    setActionError(null);
    setUploadStage('uploading');
    setUploadProgress({ sent: 0, total: picked.size });
    const form = new FormData();
    form.append('project_id', projectId);
    form.append('file', picked, picked.name);
    try {
      await uploadWithProgress('/sources/upload', form, (sent, total) =>
        setUploadProgress({ sent, total }),
      );
      setUploadStage('processing');
      setPicked(null);
      setUploadProgress(null);
      await refresh();
    } catch (e) {
      setUploadStage('idle');
      setUploadProgress(null);
      setActionError(
        uploadErrorMessage(e, maxUploadBytes.data?.max_upload_bytes ?? null),
      );
    } finally {
      setUploadStage('idle');
    }
  }

  function acceptFile(f: File | undefined | null) {
    if (!f) return;
    setActionError(null);
    setPicked(f);
  }

  async function analyze(id: string) {
    setActionError(null);
    try {
      await api(`/sources/${id}/analyze`, { method: 'POST' });
      await refresh();
    } catch (e) {
      // Multiple subtitle tracks and no choice yet → open the picker, then
      // re-run the exact same analyze automatically once a choice is saved.
      if (
        e instanceof ApiError &&
        e.status === 409 &&
        typeof e.detail === 'object' &&
        e.detail !== null &&
        (e.detail as { reason?: string }).reason ===
          'subtitle_choice_required'
      ) {
        setSubFor({ sourceId: id });
        return;
      }
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  async function subtitleChosen(id: string) {
    setSubFor(null);
    await refresh();
    await analyze(id);
  }

  async function generateEpisodeRecap(
    id: string,
    durationS: number = 75,
    introSkipS: number = 0,
    outroSkipS: number = 0,
    config?: GenerationConfig,
  ) {
    setActionError(null);
    try {
      await api(`/sources/${id}/episode-recap`, {
        method: 'POST',
        json: {
          duration_s: durationS,
          intro_skip_s: introSkipS,
          outro_skip_s: outroSkipS,
          ...(config ? { config } : {}),
        },
      });
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  async function findMoments(id: string) {
    setActionError(null);
    try {
      await api('/candidate-runs/', {
        method: 'POST',
        json: { source_id: id, requirements: { count: 5 } },
      });
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  async function renderShort(candidateId: string, config?: GenerationConfig) {
    setActionError(null);
    try {
      await api('/shorts/', {
        method: 'POST',
        json: { candidate_id: candidateId, ...(config ? { config } : {}) },
      });
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  /** The configuration modal confirmed → run the chosen flow, then close. */
  async function submitGenerate(
    config: GenerationConfig | undefined,
    recapSettings?: RecapSettings,
  ) {
    if (!genFor) return;
    setGenBusy(true);
    try {
      if (genFor.kind === 'short') {
        await renderShort(genFor.candidate.id, config);
      } else {
        await generateEpisodeRecap(
          genFor.sourceId,
          recapSettings?.durationS ?? 75,
          recapSettings?.introSkipS ?? 0,
          recapSettings?.outroSkipS ?? 0,
          config,
        );
      }
      setGenFor(null);
    } finally {
      setGenBusy(false);
    }
  }

  async function createBatch(sourceId: string, runId: string) {
    setBatchError(null);
    try {
      await api('/batches/', {
        method: 'POST',
        json: { source_id: sourceId, run_id: runId, count: 5 },
      });
      const data = await api<{ batches: Batch[] }>(`/batches/project/${projectId}`);
      setBatches(data.batches ?? []);
    } catch (e) {
      setBatchError(e instanceof Error ? e.message : String(e));
    }
  }

  /* ── Derived state ───────────────────────────────────────────────────── */

  const allSources = sources ?? [];
  const allRuns = Object.values(runs).flat();
  const completedRuns = allRuns.filter((r) => r.status === 'completed');
  const allCandidates = Object.values(candidates).flat();
  const selectableCandidates = allCandidates.filter((c) => SELECTABLE.has(c.status));

  const analysisDone =
    allSources.length > 0 &&
    allSources.every((s) => {
      const a = analyses[s.id];
      if (!a || !Array.isArray(a.stages)) return false;
      return a.stages.every(
        (st) => st?.status === 'COMPLETED' || st?.status === 'not_started',
      );
    });

  const analysisRunning = allSources.some((s) => {
    const a = analyses[s.id];
    return Array.isArray(a?.stages) && a.stages.some((st) => st?.status === 'RUNNING' || st?.status === 'PENDING');
  });

  const steps = deriveSteps(
    allSources,
    analysisDone,
    analysisRunning,
    completedRuns.length > 0,
    batches,
    shorts,
    publishableIds,
  );

  const latestRun = completedRuns[0];
  const canBatch =
    latestRun != null &&
    allSources.length > 0 &&
    allSources.every((s) => analyses[s.id] != null) &&
    selectableCandidates.length > 0;

  const analyzeActive = (s: Source) =>
    Array.isArray(analyses[s.id]?.stages) &&
    (analyses[s.id].stages.some(
      (st) => st?.status === 'PENDING' || st?.status === 'RUNNING',
    ) ?? false);

  const analysisComplete = (s: Source) => {
    const a = analyses[s.id];
    if (!a || !Array.isArray(a.stages)) return false;
    return a.stages.every(
      (st) => st?.status === 'COMPLETED' || st?.status === 'not_started',
    );
  };

  /* ── Render ──────────────────────────────────────────────────────────── */

  if (loading && !sources) return <Loading label="Loading workspace…" />;
  if (error && !sources) return <ErrorState error={error} onRetry={refresh} />;

  return (
    <>
      <PageHeader
        title="Project workspace"
        subtitle={
          allSources.length === 0
            ? 'No sources yet'
            : `${allSources.length} source${allSources.length !== 1 ? 's' : ''} · ${completedRuns.length} moment run${completedRuns.length !== 1 ? 's' : ''} · ${selectableCandidates.length} ready`
        }
        actions={
          <>
            <Link className="btn" href={`/projects/${projectId}/create`}
              title="Guided one-line flow: upload → configure → pick → review">
              Create a Short (guided)
            </Link>
            <button className="secondary" onClick={() => void refresh()}>
              Refresh
            </button>
          </>
        }
      />

      {/* Workflow — horizontal stepper, derived from real server state */}
      <Card title="Production workflow">
        <div className="workflow-steps">
          {steps.map((st, i) => (
            <Fragment key={st.label}>
              {i > 0 && (
                <div
                  className={`workflow-step-connector${steps[i - 1].state === 'done' ? ' done' : ''}`}
                  aria-hidden
                />
              )}
              <div className={`workflow-step ${st.state}`}>
                <div className="workflow-step-dot" aria-hidden>
                  {st.state === 'done' ? '✓' : st.state === 'current' ? '●' : i + 1}
                </div>
                <div className="workflow-step-label">{st.label}</div>
                {st.detail ? (
                  <div className="workflow-step-detail" title={st.detail}>
                    {st.detail}
                  </div>
                ) : (
                  <div className="workflow-step-detail" aria-hidden />
                )}
              </div>
            </Fragment>
          ))}
        </div>
      </Card>

      {/* Import form */}
      <div className="section-gap">
        <Card title="Import video">
          {/* Drop zone: click anywhere or keyboard-focus the button to open
              the native picker; drag-drop as a convenience. */}
          <div
            className={`dropzone${dragOver ? ' dragover' : ''}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              acceptFile(e.dataTransfer.files?.[0]);
            }}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            role="button"
            tabIndex={0}
            aria-label="Choose a video file to upload"
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="video/*,.mkv,.mov,.webm,.avi,.m4v,.mpg,.mpeg,.ts,.flv,.wmv,.ogv"
              style={{ display: 'none' }}
              onChange={(e) => acceptFile(e.target.files?.[0])}
            />
            {picked ? (
              <div style={{ textAlign: 'center' }}>
                <div style={{ fontWeight: 600 }}>{picked.name}</div>
                <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                  {fmtBytes(picked.size)} · click to choose a different file
                </div>
              </div>
            ) : (
              <div style={{ textAlign: 'center' }} className="muted">
                <div style={{ fontWeight: 600, color: 'var(--text)' }}>
                  Choose a video file
                </div>
                <div style={{ fontSize: 12, marginTop: 4 }}>
                  or drag &amp; drop it here — MP4, MOV, MKV, WebM and other
                  common video formats
                </div>
              </div>
            )}
          </div>
          <div
            className="btn-row"
            style={{ marginTop: 10, alignItems: 'center', gap: 12 }}
          >
            <ActionButton
              onClick={uploadPicked}
              disabled={!picked || uploadStage !== 'idle'}
              title={
                picked
                  ? 'Upload this video into the project'
                  : 'Choose a video file first'
              }
            >
              {uploadStage === 'uploading'
                ? 'Uploading…'
                : uploadStage === 'processing'
                  ? 'Verifying…'
                  : 'Upload video'}
            </ActionButton>
            {picked ? (
              <button
                type="button"
                className="ghost"
                onClick={() => {
                  setPicked(null);
                  setActionError(null);
                }}
                disabled={uploadStage !== 'idle'}
              >
                Clear
              </button>
            ) : null}
          </div>
          {/* Honest progress: real bytes sent only; server-side verify is a
              distinct stage, never a fake percentage. */}
          {uploadStage === 'uploading' && uploadProgress ? (
            <div style={{ marginTop: 10 }}>
              <ProgressBar
                fraction={
                  uploadProgress.total > 0
                    ? uploadProgress.sent / uploadProgress.total
                    : 0
                }
              />
              <div className="hint" style={{ marginTop: 4 }}>
                Uploading {fmtBytes(uploadProgress.sent)} of{' '}
                {fmtBytes(uploadProgress.total)} (
                {uploadProgress.total > 0
                  ? Math.floor((uploadProgress.sent / uploadProgress.total) * 100)
                  : 0}
                %)
              </div>
            </div>
          ) : null}
          {uploadStage === 'processing' ? (
            <div className="hint" style={{ marginTop: 10 }}>
              Upload finished — server is hashing and verifying the video…
            </div>
          ) : null}
          <div className="hint" style={{ marginTop: 6 }}>
            The file is uploaded from your computer, hashed, deduplicated
            within this project, and stored on the server.
          </div>
        </Card>
      </div>

      {actionError ? (
        <ErrorState
          error={{ message: actionError }}
          onRetry={() => setActionError(null)}
        />
      ) : null}

      {/* Sources card */}
      <div className="section-gap">
        <Card title="Sources">
          {allSources.length === 0 ? (
            <EmptyState
              title="No sources imported yet"
              hint="Upload a video above to get started."
            />
          ) : (
            allSources.map((s) => {
              const a = analyses[s.id];
              const srcRuns = runs[s.id] ?? [];
              const mediaInfo = s.media_info as {
                video?: { width?: number; height?: number; codec?: string };
                has_audio?: boolean;
                has_subtitles?: boolean;
                subtitles?: Array<{ index?: number; codec?: string; language?: string; title?: string }>;
              } | null;

              return (
                <div
                  key={s.id}
                  style={{
                    border: '1px solid var(--border)',
                    borderRadius: 'var(--radius-lg)',
                    padding: 16,
                    marginBottom: 14,
                    background: 'var(--panel-2)',
                  }}
                >
                  {/* Source header */}
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 10,
                      marginBottom: 8,
                    }}
                  >
                    <h2 style={{ margin: 0, fontSize: 'var(--text-md)' }} className="truncate">
                      {s.filename}
                    </h2>
                    <Badge status={s.status} />
                  </div>

                  <div className="flex items-center gap-2" style={{ flexWrap: 'wrap', marginBottom: mediaInfo?.video ? 6 : 10 }}>
                    <Chip>{s.size_bytes != null ? `${(s.size_bytes / 1024 / 1024).toFixed(1)} MB` : 'size —'}</Chip>
                    <Chip>{s.duration_s != null ? `${Math.round(s.duration_s / 60)} min` : 'duration —'}</Chip>
                    {s.sha256 && (
                      <Chip>
                        <span className="mono" title={s.sha256}>sha {s.sha256.slice(0, 8)}…</span>
                      </Chip>
                    )}
                    <span className="muted" style={{ fontSize: 11 }}>imported {fmtClock(s.created_at)}</span>
                  </div>

                  {mediaInfo?.video && (
                    <p className="muted" style={{ fontSize: 12, margin: '0 0 10px' }}>
                      {mediaInfo.video.codec} {mediaInfo.video.width}x
                      {mediaInfo.video.height} · audio:{' '}
                      {String(mediaInfo.has_audio ?? '?')}
                      {mediaInfo.has_subtitles ? (
                        <span>
                          {' '}· subtitles:{' '}
                          {(mediaInfo.subtitles as Array<{ language?: string }>)
                            ?.map((sub) => sub.language || 'und')
                            .join(', ')}
                        </span>
                      ) : null}
                    </p>
                  )}

                  {subtitleNote(s.subtitle_selection) && (
                    <p
                      className="muted"
                      style={{ fontSize: 12, margin: '0 0 10px' }}
                    >
                      {subtitleNote(s.subtitle_selection)}
                    </p>
                  )}

                  <div className="btn-row" style={{ marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
                    <ActionButton
                      onClick={() => void analyze(s.id)}
                      disabled={analyzeActive(s)}
                      title={
                        analyzeActive(s)
                          ? 'Analysis already in progress for this source'
                          : 'Run transcription, scene detection and metadata extraction'
                      }
                    >
                      {analyzeActive(s) ? 'Analyzing…' : 'Analyze'}
                    </ActionButton>

                    <ActionButton
                      onClick={() => setPackFor({ sourceId: s.id, filename: s.filename })}
                      disabled={!analysisComplete(s)}
                      title={
                        analysisComplete(s)
                          ? 'Generate 1-Click Multi-Format Omni-Production Pack (16 Shorts: Hindi & English moments, recaps, dialogues, teasers)'
                          : 'Analysis must complete before generating production pack'
                      }
                      style={{
                        background: 'linear-gradient(135deg, var(--accent) 0%, #7c3aed 100%)',
                        color: '#fff',
                        fontWeight: 600,
                        boxShadow: '0 2px 8px rgba(124, 58, 237, 0.35)',
                      }}
                    >
                      📦 Omni-Production Pack (16 Shorts)
                    </ActionButton>

                    <ActionButton
                      onClick={() => setGenFor({ kind: 'recap', sourceId: s.id })}
                      disabled={!analysisComplete(s)}
                      title={
                        analysisComplete(s)
                          ? 'Configure and generate a full episode story recap Short (75s)'
                          : 'Analysis must complete before generating episode recap'
                      }
                    >
                      Full Episode Story Recap (75s)
                    </ActionButton>

                    <ActionButton
                      onClick={() => void findMoments(s.id)}
                      disabled={!analysisComplete(s)}
                      title={
                        analysisComplete(s)
                          ? 'Use AI to find short 30-second candidate moments'
                          : 'Analysis must complete before finding moments'
                      }
                    >
                      Find 30s Moments
                    </ActionButton>
                  </div>

                  {/* Stages table */}
                  {a && (
                    <table style={{ fontSize: 12, width: '100%' }}>
                      <thead>
                        <tr>
                          <th>Stage</th>
                          <th>Status</th>
                          <th>Progress</th>
                          <th>Output / Error</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(Array.isArray(a.stages) ? a.stages : []).map((st) => (
                          <tr key={st.stage}>
                            <td title={st.stage}>{fmtStage(st.stage)}</td>
                            <td>
                              <Badge status={st.status ?? 'not_started'} />
                            </td>
                            <td style={{ minWidth: 90 }}>
                              {st.status === 'RUNNING' ? (
                                <ProgressBar fraction={st.progress} />
                              ) : (
                                <span className="muted">—</span>
                              )}
                            </td>
                            <td className="muted">
                              {st.error ? (
                                <span
                                  className="clamp-cell"
                                  style={{ color: 'var(--err)' }}
                                  title={st.error}
                                >
                                  {st.error.split('\n')[0]}
                                </span>
                              ) : st.output && Object.keys(st.output).length > 0 ? (
                                <span
                                  className="clamp-cell"
                                  title={JSON.stringify(
                                    st.output, null, 2)}
                                >
                                  {JSON.stringify(st.output)}
                                </span>
                              ) : (
                                '—'
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}

                  {/* Candidate runs */}
                  {srcRuns.map((run) => {
                    const cands = candidates[run.id] ?? [];
                    const counts = run.counts
                      ? Object.entries(run.counts)
                          .map(([k, v]) => `${k}=${v}`)
                          .join(' · ')
                      : '';
                    const hasSelectable = cands.some((c) =>
                      SELECTABLE.has(c.status),
                    );

                    return (
                      <div
                        key={run.id}
                        style={{
                          marginTop: 14,
                          borderTop: '1px dashed var(--border)',
                          paddingTop: 12,
                        }}
                      >
                        <div
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            marginBottom: 6,
                          }}
                        >
                          <span style={{ fontSize: 13, fontWeight: 600 }}>
                            Moment run · <Badge status={run.status} />
                          </span>
                          {hasSelectable && (
                            <Link className="btn secondary" href={`/candidates/${run.id}`}>
                              All candidates
                            </Link>
                          )}
                        </div>

                        <p className="muted" style={{ fontSize: 12, margin: '0 0 8px' }}>
                          {fmtClock(run.created_at)}
                          {counts ? ` · ${counts}` : ''}
                          {run.error ? (
                            <span style={{ color: 'var(--err)' }}>
                              {' '}
                              · {run.error.split('\n')[0].slice(0, 80)}
                            </span>
                          ) : null}
                        </p>

                        {cands.length > 0 && (
                          <table style={{ fontSize: 12, width: '100%' }}>
                            <thead>
                              <tr>
                                <th>#</th>
                                <th>Score</th>
                                <th>Range</th>
                                <th>Status</th>
                                <th>Transcript</th>
                                <th>Reasoning</th>
                                <th>Short</th>
                              </tr>
                            </thead>
                            <tbody>
                              {cands.map((c) => {
                                const ev = c.ai_evaluation as {
                                  reasoning?: string;
                                  recommendation?: string;
                                } | null;
                                return (
                                  <tr key={c.id}>
                                    <td>{c.rank ?? '—'}</td>
                                    <td className="mono">
                                      {c.final_score != null
                                        ? c.final_score.toFixed(3)
                                        : '—'}
                                    </td>
                                    <td className="mono">
                                      {c.start_s.toFixed(1)}–{c.end_s.toFixed(1)}s
                                      <span className="muted">
                                        {' '}
                                        ({c.duration_s.toFixed(1)}s)
                                      </span>
                                    </td>
                                    <td>
                                      <Badge status={c.status} />
                                    </td>
                                    <td
                                      style={{
                                        maxWidth: 220,
                                        overflow: 'hidden',
                                        textOverflow: 'ellipsis',
                                        whiteSpace: 'nowrap',
                                      }}
                                    >
                                      {c.text.slice(0, 100)}
                                      {c.text.length > 100 ? '…' : ''}
                                    </td>
                                    <td
                                      style={{
                                        maxWidth: 180,
                                        overflow: 'hidden',
                                        textOverflow: 'ellipsis',
                                        whiteSpace: 'nowrap',
                                      }}
                                    >
                                      {c.rejection_reason
                                        ? `rejected: ${c.rejection_reason}`
                                        : ev?.reasoning ?? ''}
                                    </td>
                                    <td>
                                      {SELECTABLE.has(c.status) && (
                                        <ActionButton
                                          onClick={() =>
                                            setGenFor({
                                              kind: 'short',
                                              candidate: c,
                                              sourceId: s.id,
                                            })
                                          }
                                          title="Configure and render this candidate into a Short"
                                        >
                                          Render short
                                        </ActionButton>
                                      )}
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        )}
                      </div>
                    );
                  })}
                </div>
              );
            })
          )}
        </Card>
      </div>

      {/* Candidates summary */}
      {allCandidates.length > 0 && (
        <div className="section-gap">
          <Card title="Candidates summary">
            <p style={{ margin: '0 0 10px' }}>
              {selectableCandidates.length} ready · {allCandidates.length} total
            </p>
            {latestRun && (
              <Link className="btn" href={`/candidates/${latestRun.id}`}>
                View all candidates for run {latestRun.id.slice(0, 8)}…
              </Link>
            )}
          </Card>
        </div>
      )}

      {/* Batches */}
      <div className="section-gap">
        <Card
          title="Batches"
          actions={
            <ActionButton
              onClick={async () => {
                if (latestRun) await createBatch(latestRun.source_id, latestRun.id);
              }}
              disabled={!canBatch}
              title={
                !latestRun
                  ? 'Complete a moments run first'
                  : !canBatch
                  ? 'All analysis must complete and at least one candidate must be ranked before batching'
                  : `Create a batch drawing ${selectableCandidates.length} ranked candidates from the latest run`
              }
            >
              Generate Shorts (Batch)
            </ActionButton>
          }
        >
          {batchError ? (
            <ErrorState
              error={{ message: batchError }}
              onRetry={() => setBatchError(null)}
            />
          ) : null}

          {batches.length === 0 ? (
            <EmptyState
              title="No batches yet"
              hint={
                latestRun
                  ? `${selectableCandidates.length} candidate${selectableCandidates.length !== 1 ? 's are' : ' is'} ranked and ready. Click "Generate Shorts (Batch)" above.`
                  : 'Find moments on an analyzed source, then create a batch.'
              }
            />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((b) => (
                  <tr key={b.id}>
                    <td className="mono" title={b.id}>
                      {b.id.slice(0, 8)}…
                    </td>
                    <td>
                      <Badge status={b.status} />
                    </td>
                    <td style={{ minWidth: 140 }}>
                      <ProgressBar
                        fraction={
                          b.progress.requested > 0
                            ? b.progress.completed / b.progress.requested
                            : 0
                        }
                      />
                      <div className="muted" style={{ fontSize: 11, marginTop: 3 }}>
                        {b.progress.completed}/{b.progress.requested} done ·{' '}
                        {b.progress.failed > 0 ? (
                          <span style={{ color: 'var(--err)' }}>
                            {b.progress.failed} failed
                          </span>
                        ) : (
                          `${b.progress.pending} pending`
                        )}
                      </div>
                    </td>
                    <td className="muted">{fmtClock(b.created_at)}</td>
                    <td>
                      <Link className="btn secondary" href={`/batches/${b.id}`}>
                        Open batch
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      {genFor && (
        <GenerateShortModal
          title={
            genFor.kind === 'short'
              ? 'Generate Short — configuration'
              : 'Full Episode Story Recap — configuration'
          }
          confirmLabel={
            genFor.kind === 'short' ? 'Generate Short' : 'Generate Recap'
          }
          note={
            [
              genFor.kind === 'short'
                ? 'Defaults are the server settings — only changed values are sent.'
                : 'Configure the story duration and intro/outro trimming; style and voice settings apply to the recap.',
              subtitleNote(
                allSources.find((x) => x.id === genFor.sourceId)
                  ?.subtitle_selection,
              ),
            ]
              .filter(Boolean)
              .join(' ')
          }
          showDuration={genFor.kind === 'short'}
          isRecap={genFor.kind === 'recap'}
          durationHint={
            genFor.kind === 'short'
              ? `This candidate window is ${genFor.candidate.duration_s.toFixed(0)}s — the range must include it.`
              : undefined
          }
          busy={genBusy}
          onConfirm={(cfg, recapSettings) => void submitGenerate(cfg, recapSettings)}
          onClose={() => setGenFor(null)}
        />
      )}

      {subFor && (
        <SubtitlePickerModal
          sourceId={subFor.sourceId}
          filename={
            allSources.find((x) => x.id === subFor.sourceId)?.filename ??
            'this video'
          }
          onDone={() => void subtitleChosen(subFor.sourceId)}
          onClose={() => setSubFor(null)}
        />
      )}

      {packFor && (
        <ProductionPackModal
          sourceId={packFor.sourceId}
          sourceFilename={packFor.filename}
          isOpen={true}
          onClose={() => setPackFor(null)}
          onSuccess={async (batchId) => {
            setPackFor(null);
            await refresh();
            router.push(`/batches/${batchId}`);
          }}
        />
      )}
    </>
  );
}
