'use client';

/**
 * Guided "Create a Short" wizard — the main production line:
 *
 *   home (everything in this project, revisit anytime)
 *   upload → configure (transcript source + short type + generation
 *   settings on ONE screen) → analyze (auto) → moments (auto) → pick
 *   candidates (multi-select = many Shorts) → generate (live, per short)
 *   → review queue (approve / request-changes each) → done.
 *
 * Pure frontend orchestration over the existing API; every step's POST is
 * idempotent server-side, so Retry always re-issues the same call safely.
 * A page reload resumes from real DB state (source → analysis → run →
 * shorts), never from localStorage fiction. Leave mid-flow, open another
 * project, come back — the same flow reopens.
 */

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { ConfirmProjectDelete, type DeletableProject } from '@/components/confirm-delete-modal';

import {
  API_URL,
  ApiError,
  api,
  fmtBytes,
  mediaUrl,
  uploadErrorMessage,
  uploadWithProgress,
  useApi,
  usePolling,
} from '@/lib/api';
import {
  ActionButton,
  Badge,
  Card,
  Chip,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  ProgressBar,
  ScoreBar,
} from '@/components/ui';
import { useGenerateConfigForm, GenerateConfigFields } from '@/components/generate-config';
import { WatermarkPositioner } from '@/components/watermark-positioner';
import { TimelineCut, TimelineSectionEditor } from '@/components/timeline-section-editor';
import {
  SubtitleTrackFields,
  TRANSCRIBE_ID,
  defaultChoice,
  selectionBody,
  useSubtitleTracks,
  type SubtitleTracksResponse,
} from '@/components/subtitle-picker';

/* ── Types mirrored from the live API ───────────────────────────────────── */

type Source = {
  id: string;
  project_id: string;
  filename: string;
  status: string;
  size_bytes: number | null;
  duration_s: number | null;
  created_at: string;
};

type Stage = {
  stage: string;
  status: string | null;
  progress: number;
  error: string | null;
};

type Analysis = { source_id: string; source_status: string; stages: Stage[] };

type CandidateRun = {
  id: string;
  status: string;
  error: string | null;
  created_at: string;
  counts?: { ranked?: number; selected?: number; shortage?: number; duplicates?: number };
  requirements?: {
    narration_preference?: 'any' | 'narrated' | 'original_audio';
    /** Wizard mode stored so the correct Pick/Studio screen is restored on resume. */
    wizard_mode?: 'highlights' | 'recap' | 'pack' | 'series';
  };
};

type Candidate = {
  id: string;
  start_s: number;
  end_s: number;
  duration_s: number;
  text: string;
  status: string;
  final_score: number | null;
  rank: number | null;
  ai_evaluation: { reasoning?: string } | null;
  /** Set client-side: created_at of the run this candidate came from. */
  _runAt?: string;
};

type Review = {
  status: string;
  checklist?: Record<string, boolean>;
};

type ShortFull = {
  id: string;
  status: string;
  error: string | null;
  source_id: string;
  candidate_id?: string;
  created_at: string;
  review?: Review | null;
  meta?: { review?: Review } | null;
};

/* ── Constants ───────────────────────────────────────────────────────────── */

type Phase =
  | 'home' | 'upload' | 'configure' | 'analyze' | 'moments' | 'pick'
  | 'generate' | 'review' | 'done';

const PHASE_INDEX: Record<Phase, number> = {
  home: 0, upload: 0, configure: 1, analyze: 2, moments: 3, pick: 4,
  generate: 5, review: 6, done: 7,
};
const STEP_LABELS = ['Upload', 'Configure', 'Analyze', 'Moments', 'Pick', 'Generate', 'Review', 'Done'];

const RUN_DONE = new Set(['completed', 'failed', 'cancelled']);
const SHORT_DONE = new Set(['completed', 'failed', 'cancelled']);
const SELECTABLE = new Set(['selected', 'ranked']);

const CHECKLIST: [string, string][] = [
  ['narration_clear', 'Narration is clear'],
  ['narration_matches_moment', 'Narration matches the moment'],
  ['hook_strong', 'Hook is strong'],
  ['captions_readable', 'Captions are readable'],
  ['captions_safe_area', 'Captions stay in the safe area'],
  ['framing_ok', 'Framing looks right'],
  ['thumbnail_ok', 'Thumbnail looks right'],
  ['audio_balanced', 'Audio is balanced'],
  ['no_render_errors', 'No render errors'],
  ['duration_ok', 'Duration is right'],
  ['requirements_met', 'Meets what I asked for'],
];

/* ── Stepper header (reuses workspace .workflow-steps styling) ──────────── */

function Stepper({ phase, hasSource, flags, onJump }: {
  phase: Phase | null;
  hasSource: boolean;
  /** Per-step "has the data this step needs" — index-aligned with STEP_LABELS. */
  flags: boolean[];
  onJump: (step: number) => void;
}) {
  const current = phase ? PHASE_INDEX[phase] : 1;
  return (
    <div className="workflow-steps">
      {STEP_LABELS.map((label, i) => {
        let state = i < current ? 'done' : i === current ? 'current' : 'todo';
        // On the overview, show real progress: upload done once a source exists.
        if (phase === 'home') {
          state = i === 0 ? (hasSource ? 'done' : 'current') : 'todo';
        }
        const jumpable = flags[i] && state !== 'current'
          && !(phase === 'home' && i === 0);
        return (
          <Fragment key={label}>
            {i > 0 && (
              <div
                className={`workflow-step-connector${i - 1 < current || (phase === 'home' && i === 1 && hasSource) ? ' done' : ''}`}
                aria-hidden
              />
            )}
            <div
              className={`workflow-step ${state}${jumpable ? ' clickable' : ''}`}
              role={jumpable ? 'button' : undefined}
              tabIndex={jumpable ? 0 : undefined}
              title={
                state === 'current' ? undefined
                : flags[i] ? `Go to ${label}`
                : `${label} — nothing to show yet`}
              onClick={jumpable ? () => onJump(i) : undefined}
              onKeyDown={jumpable
                ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onJump(i); } }
                : undefined}
            >
              <div className="workflow-step-dot" aria-hidden>
                {state === 'done' ? '✓' : state === 'current' ? '●' : i + 1}
              </div>
              <div className="workflow-step-label">{label}</div>
              <div className="workflow-step-detail" aria-hidden />
            </div>
          </Fragment>
        );
      })}
    </div>
  );
}

export type WizardStyleOption = {
  id: string;
  mode: 'highlights' | 'recap' | 'pack' | 'series';
  renderProfile: string;
  defaultTone: string;
  title: string;
  badge: string;
  description: string;
  tags: string[];
};

export const WIZARD_STYLES: WizardStyleOption[] = [
  {
    id: 'series',
    mode: 'series',
    renderProfile: 'viral_hook',
    defaultTone: 'viral_hook',
    title: '🎬 Episodic Shorts Series',
    badge: 'Multi-Part Viral Story',
    description: 'Sequentially numbered series (Part 1, Part 2, Part 3) with verbatim dialogue review, AI hook generation, and shared branding.',
    tags: ['Part 1, 2, 3...', 'Dialogue-Aware Hooks', 'Shared Branding', 'Batch Studio'],
  },
  {
    id: 'recap',
    mode: 'recap',
    renderProfile: 'episode_recap',
    defaultTone: 'anime_recap',
    title: '📖 Full Episode Story Recap',
    badge: '1 Complete Story Short',
    description: 'Synthesizes the entire episode storyline into one continuous narrated Short. Show audio is muted so the voiceover & background music lead.',
    tags: ['Full Plot Arc', 'Muted Show Audio', 'Presentation Layout', 'Karaoke Subtitles'],
  },
  {
    id: 'viral_hook',
    mode: 'highlights',
    renderProfile: 'viral_hook',
    defaultTone: 'viral_hook',
    title: '🚀 Viral Hook Moments',
    badge: 'High Retention Moments',
    description: 'AI ranks best ~30s clips with 1.25x punch-in zooms, curiosity hook headline, and dynamic audio ducking.',
    tags: ['1.25x Camera Zoom', 'Hook Headline', 'Looping Pacing', 'AI Moments'],
  },
  {
    id: 'story_drama',
    mode: 'highlights',
    renderProfile: 'story_drama',
    defaultTone: 'suspense_mystery',
    title: '🎭 Dramatic Cinema Moments',
    badge: 'Cinematic Pacing',
    description: '24fps cinematic aesthetic, deep audio ducking, suspenseful arc progression, and beat-director pacing.',
    tags: ['24fps Cinema', 'Deep Ducking', 'Mystery Arc', 'AI Moments'],
  },
  {
    id: 'anime_recap',
    mode: 'highlights',
    renderProfile: 'anime_recap',
    defaultTone: 'anime_recap',
    title: '⚡ Anime Explainer Moments',
    badge: 'Hyper-Speed Explainer',
    description: 'Rapid 260 WPM commentary with 2.0s fast scene cuts, hyper-focused recap tone, and punchy narration.',
    tags: ['260 WPM', '2.0s Fast Cuts', 'Hype Commentary', 'AI Moments'],
  },
  {
    id: 'pack',
    mode: 'pack',
    renderProfile: '',
    defaultTone: '',
    title: '📦 1-Click Omni-Production Pack',
    badge: 'Multi-Short Batch Engine',
    description: 'Generate Hindi moments, English moments, story recaps, dialogue punchlines, and promo teasers all at once.',
    tags: ['Multi-Language', 'Recaps + Moments', 'Punchlines', '1-Click Batch'],
  },
  {
    id: 'custom',
    mode: 'highlights',
    renderProfile: '',
    defaultTone: '',
    title: '🛠️ Custom / Classic Highlights',
    badge: 'Manual Control',
    description: 'Standard AI highlight moment discovery with complete manual control over framing, audio ducking, and tone.',
    tags: ['Custom Framing', 'Custom Audio', 'Manual Director', 'AI Moments'],
  },
];

/* ── Main component ───────────────────────────────────────────────────────── */

export default function Wizard({ projectId }: { projectId: string }) {
  const router = useRouter();

  type ProjectDetails = {
    id: string;
    name: string;
    status: string;
    created_at: string;
    updated_at: string;
  };

  const projectData = useApi<ProjectDetails>(`/projects/${projectId}`);
  const projectSummaries = useApi<{ projects: DeletableProject[] }>('/projects/summary');
  const activeProjectSummary: DeletableProject | null =
    projectSummaries.data?.projects?.find((p) => p.id === projectId) ??
    (projectData.data ? { id: projectData.data.id, name: projectData.data.name } : null);

  const [isRenaming, setIsRenaming] = useState(false);
  const [renameValue, setRenameValue] = useState('');
  const [renameBusy, setRenameBusy] = useState(false);

  const [isDeleting, setIsDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);

  async function handleRename() {
    const next = renameValue.trim();
    if (!next) return;
    setRenameBusy(true);
    try {
      await api(`/projects/${projectId}`, { method: 'PATCH', json: { name: next } });
      setIsRenaming(false);
      void projectData.refresh();
      void projectSummaries.refresh();
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: null,
      });
    } finally {
      setRenameBusy(false);
    }
  }

  async function handleDeleteProject(force: boolean = false) {
    setDeleteError(null);
    setDeleteBusy(true);
    try {
      await api(`/projects/${projectId}${force ? '?force=true' : ''}`, { method: 'DELETE' });
      router.push('/projects');
    } catch (e) {
      setDeleteError(
        e instanceof ApiError
          ? e.message
          : 'Delete failed. The project was left untouched.',
      );
    } finally {
      setDeleteBusy(false);
    }
  }

  const [phase, setPhase] = useState<Phase | null>(null); // null = resuming
  const [source, setSource] = useState<Source | null>(null);
  const [selectedStyleId, setSelectedStyleId] = useState<string>('recap');
  const [mode, setMode] = useState<'highlights' | 'recap' | 'pack' | 'series'>('series');
  const [recapS, setRecapS] = useState(50);
  const [introSkipS, setIntroSkipS] = useState(0);
  const [outroSkipS, setOutroSkipS] = useState(0);
  const [timelineCuts, setTimelineCuts] = useState<TimelineCut[]>([]);

  const handleTimelineCutsChange = (newCuts: TimelineCut[]) => {
    setTimelineCuts(newCuts);
    const startCut = newCuts.find((c) => c.start_s <= 0.001);
    setIntroSkipS(startCut ? startCut.end_s : 0);
    const dur = source?.duration_s;
    if (typeof dur === 'number' && dur > 0) {
      const endCut = newCuts.find((c) => Math.abs(c.end_s - dur) <= 0.5);
      setOutroSkipS(endCut ? Math.max(0, Math.round(dur - endCut.start_s)) : 0);
    }
  };
  const [count, setCount] = useState(5);
  const [minS, setMinS] = useState(30);
  const [maxS, setMaxS] = useState(60);

  // Episodic Series options & studio state
  const [seriesPartsCount, setSeriesPartsCount] = useState<number>(3);
  const [seriesHookHeadline, setSeriesHookHeadline] = useState<Record<string, string>>({});
  const [seriesHookAngles, setSeriesHookAngles] = useState<
    Record<string, Array<{ angle: string; headline: string; title: string; description_hook?: string }>>
  >({});
  const [loadingHooksFor, setLoadingHooksFor] = useState<Record<string, boolean>>({});
  const [hookProvenance, setHookProvenance] = useState<Record<string, string>>({});
  const [seriesPreviewCandidateId, setSeriesPreviewCandidateId] = useState<string | null>(null);
  const [seriesBadgeDisabled, setSeriesBadgeDisabled] = useState<boolean>(false);
  const [seriesHookDisabled, setSeriesHookDisabled] = useState<boolean>(false);
  const [seriesVoiceMode, setSeriesVoiceMode] = useState<'original_audio' | 'narrated'>('original_audio');
  const [seriesBgmVolume, setSeriesBgmVolume] = useState<number>(0.08); // 8% recommended subtle suspense ambient
  const [seriesFocusTone, setSeriesFocusTone] = useState<string>('suspense_mystery');
  const [seriesAntiCopyrightShield, setSeriesAntiCopyrightShield] = useState<boolean>(true);
  const [seriesBgmTrack, setSeriesBgmTrack] = useState<string>('auto');
  const [musicUploading, setMusicUploading] = useState<boolean>(false);
  const [customMusicList, setCustomMusicList] = useState<Array<{ id: string; title: string }>>([]);
  const musicFileInputRef = useRef<HTMLInputElement | null>(null);

  // Production pack options (when mode === 'pack')
  const [includeHindiMoments, setIncludeHindiMoments] = useState(false);
  const [hindiMomentsCount, setHindiMomentsCount] = useState(5);
  const [includeEnglishMoments, setIncludeEnglishMoments] = useState(true);
  const [englishMomentsCount, setEnglishMomentsCount] = useState(5);
  const [includeHindiRecap, setIncludeHindiRecap] = useState(false);
  const [includeEnglishRecap, setIncludeEnglishRecap] = useState(true);
  const [includeDialogues, setIncludeDialogues] = useState(true);
  const [dialoguesCount, setDialoguesCount] = useState(2);
  const [includeTeasers, setIncludeTeasers] = useState(true);
  const [teasersCount, setTeasersCount] = useState(2);
  const [hindiVoice, setHindiVoice] = useState('');
  const [englishVoice, setEnglishVoice] = useState('');
  const [packNotice, setPackNotice] = useState('');

  const packTotalCount = (includeHindiMoments ? hindiMomentsCount : 0) +
    (includeEnglishMoments ? englishMomentsCount : 0) +
    (includeHindiRecap ? 1 : 0) +
    (includeEnglishRecap ? 1 : 0) +
    (includeDialogues ? dialoguesCount : 0) +
    (includeTeasers ? teasersCount : 0);

  const [runId, setRunId] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [usedCands, setUsedCands] = useState<string[]>([]);
  // All Shorts in the current flow (multi-pick → many Shorts; versions grow it).
  const [shortIds, setShortIds] = useState<string[]>([]);
  const [shortsMap, setShortsMap] = useState<Record<string, ShortFull>>({});
  const [activeShortId, setActiveShortId] = useState<string | null>(null);
  const [error, setError] = useState<
    { message: string; retry: (() => void) | null } | null
  >(null);
  const [busy, setBusy] = useState(false);

  // Home overview data
  const homeSources = useApi<Source[]>(
    phase === 'home' ? `/sources/project/${projectId}` : null,
  );
  const [homeShorts, setHomeShorts] = useState<ShortFull[]>([]);
  const [homeTick, setHomeTick] = useState(0);

  // Upload state
  const [picked, setPicked] = useState<File | null>(null);
  const [uploadStage, setUploadStage] = useState<'idle' | 'uploading' | 'processing'>('idle');
  const [uploadProgress, setUploadProgress] = useState<{ sent: number; total: number } | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const maxUpload = useApi<{ max_upload_bytes?: number } | null>('/health');
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Transcript source (configure step)
  const sub = useSubtitleTracks(phase === 'configure' && source ? source.id : null);
  const [choice, setChoice] = useState<string>(TRANSCRIBE_ID);
  const [subSynced, setSubSynced] = useState(false);
  useEffect(() => {
    if (sub.data && !subSynced) {
      setChoice(defaultChoice(sub.data));
      setSubSynced(true);
    }
  }, [sub.data, subSynced]);

  const gen = useGenerateConfigForm();

  const handleSelectStyle = (st: WizardStyleOption) => {
    setSelectedStyleId(st.id);
    setMode(st.mode);
    const nextForm = { ...gen.form };
    nextForm.render_profile = st.renderProfile;
    if (st.defaultTone) {
      nextForm.tone = st.defaultTone;
    }
    gen.setForm(nextForm);
  };

  /* ── Short-status polling (list of ids, not one path) ──────────────────── */
  const idsKey = shortIds.join(',');
  const refreshShorts = useCallback(async () => {
    const ids = idsKey ? idsKey.split(',') : [];
    if (ids.length === 0) return;
    const res = await Promise.allSettled(
      ids.map((id) => api<ShortFull>(`/shorts/${id}`)),
    );
    setShortsMap((prev) => {
      const next = { ...prev };
      res.forEach((r, i) => {
        if (r.status === 'fulfilled' && r.value) next[ids[i]] = r.value;
      });
      return next;
    });
  }, [idsKey]);

  useEffect(() => {
    if (phase !== 'generate' && phase !== 'review' && phase !== 'done') return;
    if (!idsKey) return;
    void refreshShorts();
    if (phase !== 'generate') return;
    const t = setInterval(() => void refreshShorts(), 2000);
    return () => clearInterval(t);
  }, [phase, idsKey, refreshShorts]);

  /* ── Resume from real server state on load ─────────────────────────────── */
  const resumed = useRef(false);

  /** Load candidates from ALL completed runs (newest first) so Pick
   * shows the full history, not just the latest run. */
  async function loadAllCandidates(rs: CandidateRun[]) {
    const completed = (Array.isArray(rs) ? rs : [])
      .filter((r) => r && r.status === 'completed')
      .sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''));
    if (completed.length === 0) return;
    setRunId(completed[0].id);
    const lists = await Promise.allSettled(
      completed.map((r) =>
        api<Candidate[]>(`/candidate-runs/${r.id}/candidates`)
          .then((cs) => (Array.isArray(cs) ? cs : []).map((c) => ({ ...c, _runAt: r.created_at })))),
    );
    const all = lists.flatMap((l) => (l.status === 'fulfilled' && Array.isArray(l.value) ? l.value : []));
    const latest = all
      .filter((c) => c && c._runAt === completed[0].created_at && SELECTABLE.has(c.status))
      .sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99));
    setCandidates(all);
    setSelectedIds(latest.length > 0 ? [latest[0].id] : []);
  }

  /** Jump into the right step for one source, using real DB state. */
  async function resumeFromSource(src: Source, allShorts?: ShortFull[]) {
    setSource(src);
    setSubSynced(false);
    setError(null);
    try {
      const [rawShorts, rawRuns] = await Promise.all([
        allShorts ?? api<ShortFull[]>(
          `/shorts/?project_id=${encodeURIComponent(projectId)}`,
        ).catch(() => [] as ShortFull[]),
        api<CandidateRun[]>(`/sources/${src.id}/candidate-runs`)
          .catch(() => [] as CandidateRun[]),
      ]);
      const shorts = Array.isArray(rawShorts) ? rawShorts : [];
      const runs = Array.isArray(rawRuns) ? rawRuns : [];
      const mine = shorts
        .filter((s) => s && s.source_id === src.id)
        .sort((a, b) => (a.created_at || '').localeCompare(b.created_at || ''));

      // Candidates from EVERY completed run (newest first) so Pick shows the
      // full history; shorts already made from a candidate are badged.
      await loadAllCandidates(runs).catch(() => undefined);
      setUsedCands(mine.map((s) => s?.candidate_id).filter(Boolean) as string[]);

      if (mine.length > 0) {
        setShortIds(mine.map((m) => m?.id).filter(Boolean) as string[]);
        if (mine.some((s) => s && !SHORT_DONE.has(s.status))) { autoFlow.current = true; setPhase('generate'); return; }
        if (mine.some((s) => s && s.status === 'completed' && s.review?.status !== 'approved')) {
          setPhase('review');
          return;
        }
        setPhase('done');
        return;
      }

      const run = runs.length > 0
        ? runs.reduce((a, b) => ((a?.created_at || '') >= (b?.created_at || '') ? a : b))
        : null;
      if (run?.requirements?.narration_preference === 'narrated'
        || run?.requirements?.narration_preference === 'original_audio') {
        setSeriesVoiceMode(run.requirements.narration_preference);
      }
      // Restore the wizard mode (highlights / recap / pack / series) from the
      // saved requirements so the correct Pick screen is shown on resume.
      // Without this, `mode` always defaults to 'series' and non-series runs
      // incorrectly show the Series Studio step.
      if (run?.requirements?.wizard_mode) {
        setMode(run.requirements.wizard_mode);
        const matchingStyle = WIZARD_STYLES.find((s) => s.mode === run.requirements!.wizard_mode);
        if (matchingStyle) setSelectedStyleId(matchingStyle.id);
      }
      if (run && run.status === 'completed') { setPhase('pick'); return; }
      if (run && RUN_DONE.has(run.status)) {
        setPhase('moments');
        setError({
          message: run.error ?? 'The moments run failed. Press Start to retry.',
          retry: () => void startMoments(),
        });
        return;
      }
      if (run) { setRunId(run.id); autoFlow.current = true; setPhase('moments'); return; }

      const analysis = await api<Analysis>(`/sources/${src.id}/analysis`)
        .catch(() => null);
      if (analysis && Array.isArray(analysis.stages) && analysis.stages.some(
        (s) => s && (s.status === 'PENDING' || s.status === 'RUNNING'))) {
        autoFlow.current = true;
        setPhase('analyze');
        return;
      }
      setPhase('configure');
    } catch {
      setPhase('home');
    }
  }

  useEffect(() => {
    if (resumed.current) return;
    resumed.current = true;
    void (async () => {
      try {
        const rawSources = await api<Source[]>(`/sources/project/${projectId}`).catch(() => [] as Source[]);
        const sources = Array.isArray(rawSources) ? rawSources : [];
        if (sources.length === 0) { setPhase('upload'); return; }
        const rawShorts = await api<ShortFull[]>(
          `/shorts/?project_id=${encodeURIComponent(projectId)}`,
        ).catch(() => [] as ShortFull[]);
        const shorts = Array.isArray(rawShorts) ? rawShorts : [];
        // An unfinished Short anywhere reopens that source's flow.
        const inFlight = shorts.find((s) => s && !SHORT_DONE.has(s.status));
        const inReview = shorts.find(
          (s) => s && s.status === 'completed' && s.review?.status !== 'approved',
        );
        const pickSrc = inFlight ?? inReview;
        const latest = sources.reduce((a, b) =>
          (a?.created_at || '') >= (b?.created_at || '') ? a : b,
        );
        if (pickSrc) {
          const src = sources.find((s) => s && s.id === pickSrc.source_id) ?? latest;
          void resumeFromSource(src, shorts);
        } else {
          void resumeFromSource(latest, shorts);
        }
      } catch {
        setPhase('upload');
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  /* ── Home overview refresh ─────────────────────────────────────────────── */
  useEffect(() => {
    if (phase !== 'home') return;
    void api<ShortFull[]>(`/shorts/?project_id=${encodeURIComponent(projectId)}`)
      .then(setHomeShorts)
      .catch(() => setHomeShorts([]));
  }, [phase, projectId, homeTick]);

  /* ── Pollers (only while their step is showing) ────────────────────────── */
  const analysis = usePolling<Analysis>(
    phase === 'analyze' && source ? `/sources/${source.id}/analysis` : null,
    (a) => Array.isArray(a?.stages) && a.stages.some((s) => s?.status === 'PENDING' || s?.status === 'RUNNING'),
  );
  const runs = usePolling<CandidateRun[]>(
    phase === 'moments' && source ? `/sources/${source.id}/candidate-runs` : null,
    (rs) => Array.isArray(rs) && rs.some((r) => r && !RUN_DONE.has(r.status)),
  );

  /* ── Step transitions driven by polled state ───────────────────────────── */
  const advancedRef = useRef(false);
  const afterAnalyzeRef = useRef<() => Promise<void>>(async () => {});
  // Auto-advance between steps only while the flow is "armed" (a real run is
  // in progress). Clicking the timeline disarms so back-navigation sticks.
  const autoFlow = useRef(false);

  useEffect(() => {
    if (phase !== 'analyze') { advancedRef.current = false; return; }
    const a = analysis.data;
    if (!a || advancedRef.current || !Array.isArray(a.stages)) return;
    const failed = a.stages.find((s) => s?.status === 'FAILED');
    if (failed) {
      setError({
        message: `Analysis stage "${failed.stage}" failed: ${failed.error ?? 'no detail'}`,
        retry: () => void startAnalyze(),
      });
      return;
    }
    const active = a.stages.some((s) => s?.status === 'PENDING' || s?.status === 'RUNNING');
    const anyDone = a.stages.some((s) => s?.status === 'COMPLETED');
    if (!active && anyDone && autoFlow.current) {
      advancedRef.current = true;
      void afterAnalyzeRef.current();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, analysis.data]);

  useEffect(() => {
    if (phase !== 'moments') return;
    const rs = runs.data;
    if (!Array.isArray(rs) || rs.length === 0) return;
    const run = (runId && rs.find((r) => r && r.id === runId))
      || rs.reduce((a, b) => ((a?.created_at || '') >= (b?.created_at || '') ? a : b));
    if (run.status === 'completed' && !autoFlow.current) return;
    if (run.status === 'completed') {
      setRunId(run.id);
      void (async () => {
        try {
          await loadAllCandidates(rs);
          setPhase('pick');
        } catch (e) {
          setError({
            message: e instanceof Error ? e.message : String(e),
            retry: null,
          });
        }
      })();
    } else if (RUN_DONE.has(run.status)) {
      setError({
        message: run.error ?? 'The moments run failed.',
        retry: () => void startMoments(),
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, runs.data, runId]);

  // Review → done when nothing un-approved remains (all shorts accounted for).
  const reviewable = (Array.isArray(shortIds) ? shortIds : []).filter((id) => {
    const s = shortsMap[id];
    return s && s.status === 'completed' && s.review?.status !== 'approved';
  });

  // Generate → Autopilot review when every Short reached a terminal state.
  useEffect(() => {
    if (phase !== 'generate' || !idsKey) return;
    const ids = idsKey.split(',');
    const list = ids.map((id) => shortsMap[id]).filter(Boolean) as ShortFull[];
    if (list.length === ids.length && list.every((s) => SHORT_DONE.has(s.status))
      && autoFlow.current) {
      if (list.some((s) => s.status === 'completed')) {
        // Automatically direct creator to central Autopilot "Needs Review" screen
        router.push('/autopilot');
      } else if (reviewable.length > 0) {
        router.push('/autopilot');
      } else if (list.every((s) => s.status === 'completed')) {
        setPhase('done');
      }
    }
  }, [phase, shortsMap, idsKey, reviewable.length, router]);

  useEffect(() => {
    if (phase !== 'review' || !idsKey) return;
    const ids = idsKey.split(',');
    const list = ids.map((id) => shortsMap[id]).filter(Boolean) as ShortFull[];
    if (list.length === ids.length && list.every((s) => SHORT_DONE.has(s.status))
      && reviewable.length === 0 && autoFlow.current) {
      setPhase('done');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, shortsMap, idsKey, reviewable.length]);

  useEffect(() => {
    fetch(`${API_URL}/music/catalog`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.custom)) {
          setCustomMusicList(data.custom.map((t: any) => ({ id: t.id, title: t.title })));
        }
      })
      .catch(() => {});
  }, []);

  const activeId = (activeShortId && reviewable.includes(activeShortId))
    ? activeShortId
    : reviewable[0] ?? null;
  const activeShort = activeId ? shortsMap[activeId] ?? null : null;
  const failedShorts = (Array.isArray(shortIds) ? shortIds : [])
    .map((id) => shortsMap[id])
    .filter((s) => s && (s.status === 'failed' || s.status === 'cancelled'));

  /* ── Actions ────────────────────────────────────────────────────────────── */

  function resetAll() {
    setSource(null);
    setRunId(null);
    setCandidates([]);
    setSelectedIds([]);
    setShortIds([]);
    setShortsMap({});
    setActiveShortId(null);
    setError(null);
    setPicked(null);
    setSubSynced(false);
    setSelectedStyleId('series');
    setMode('series');
    setSeriesHookHeadline({});
    setSeriesHookAngles({});
    setLoadingHooksFor({});
    setSeriesPreviewCandidateId(null);
    setPhase('upload');
  }

  async function uploadPicked() {
    if (!picked) return;
    setError(null);
    setUploadStage('uploading');
    setUploadProgress({ sent: 0, total: picked.size });
    const form = new FormData();
    form.append('project_id', projectId);
    form.append('file', picked, picked.name);
    try {
      const created = await uploadWithProgress('/sources/upload', form, (sent, total) =>
        setUploadProgress({ sent, total }),
      ) as Source | null;
      setUploadStage('processing');
      setPicked(null);
      setUploadProgress(null);
      let src = created;
      if (!src || !src.id) {
        const sources = await api<Source[]>(`/sources/project/${projectId}`);
        src = sources.reduce((a, b) => (a.created_at >= b.created_at ? a : b));
      }
      setSource(src);
      setSubSynced(false);
      setRunId(null);
      setCandidates([]);
      setShortIds([]);
      setShortsMap({});
      setPhase('configure');
    } catch (e) {
      setError({
        message: uploadErrorMessage(e, maxUpload.data?.max_upload_bytes ?? null),
        retry: () => void uploadPicked(),
      });
    } finally {
      setUploadStage('idle');
    }
  }

  async function startConfigure() {
    if (!source) return;
    setError(null);
    if (minS >= maxS) {
      setError({ message: `Duration range invalid: min (${minS}s) must be less than max (${maxS}s).`, retry: null });
      return;
    }
    setBusy(true);
    try {
      // Persist the transcript-source choice BEFORE analyze (the analyze
      // gate 409s until a choice exists for multi-track sources).
      if (sub.data) {
        await api(`/sources/${source.id}/subtitle-selection`, {
          method: 'POST',
          json: selectionBody(choice),
        });
      }
      await startAnalyze();
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void startConfigure(),
      });
    } finally {
      setBusy(false);
    }
  }

  async function startAnalyze() {
    if (!source) return;
    setError(null);
    advancedRef.current = false;
    try {
      await api(`/sources/${source.id}/analyze`, { method: 'POST' });
      autoFlow.current = true;
      setPhase('analyze');
      await analysis.refresh();
    } catch (e) {
      if (
        e instanceof ApiError && e.status === 409 &&
        (e.detail as { reason?: string })?.reason === 'subtitle_choice_required'
      ) {
        setError({
          message: 'Pick the transcript source first, then press Start.',
          retry: null,
        });
        setPhase('configure');
        return;
      }
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void startAnalyze(),
      });
    }
  }

  /* Runs after analysis completes — branches on the short type. */
  afterAnalyzeRef.current = async () => {
    if (!source) return;
    setError(null);
    try {
      if (mode === 'pack') {
        setPackNotice('');
        const resp = await api<{
          batch_id: string;
          total_shorts_queued: number;
          items: Array<{ short_id: string }>;
          shortages: Record<string, number>;
        }>(
          `/sources/${source.id}/production-pack`,
          {
            method: 'POST',
            json: {
              include_hindi_moments: includeHindiMoments,
              hindi_moments_count: hindiMomentsCount,
              include_english_moments: includeEnglishMoments,
              english_moments_count: englishMomentsCount,
              include_hindi_recap: includeHindiRecap,
              include_english_recap: includeEnglishRecap,
              recap_duration_s: recapS,
              include_popular_dialogues: includeDialogues,
              dialogues_count: dialoguesCount,
              include_promo_teasers: includeTeasers,
              teasers_count: teasersCount,
              intro_skip_s: introSkipS,
              outro_skip_s: outroSkipS,
              timeline_cuts: timelineCuts,
              hindi_voice: hindiVoice || undefined,
              english_voice: englishVoice || undefined,
              render_framing: gen.form.render_framing,
              render_encoder: gen.form.render_encoder,
              captions_enabled: gen.form.captions_enabled,
              config: gen.build({ skipDuration: true, skipScript: true }),
              bg_template_id: gen.form.bg_template_id || undefined,
              bg_window_x: gen.form.bg_window_x,
              bg_window_y: gen.form.bg_window_y,
              bg_window_w: gen.form.bg_window_w,
              bg_window_h: gen.form.bg_window_h,
            },
          },
        );
        setShortIds(Array.isArray(resp?.items) ? resp.items.map((s) => s.short_id) : []);
        const shortages = Object.entries(resp.shortages ?? {});
        setPackNotice(shortages.length
          ? `Created ${resp.total_shorts_queued} shorts. Not enough distinct scenes for: ${shortages.map(([type, missing]) => `${type.replaceAll('_', ' ')} (${missing} fewer)`).join(', ')}.`
          : '');
        setShortsMap({});
        autoFlow.current = true;
        setPhase('generate');
      } else if (mode === 'recap') {
        const resp = await api<{ short: { id: string } }>(
          `/sources/${source.id}/episode-recap`,
          {
            method: 'POST',
            json: {
              duration_s: recapS,
              intro_skip_s: introSkipS,
              outro_skip_s: outroSkipS,
              timeline_cuts: timelineCuts,
              ...(gen.build({ skipDuration: true }) ? { config: gen.build({ skipDuration: true }) } : {}),
            },
          },
        );
        setShortIds([resp.short.id]);
        setShortsMap({});
        autoFlow.current = true;
        setPhase('generate');
      } else {
        await startMoments();
      }
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void afterAnalyzeRef.current(),
      });
    }
  };

  async function startMoments() {
    if (!source) return;
    setError(null);
    try {
      const isSeries = mode === 'series' || selectedStyleId === 'series';
      const isOriginalVoice = seriesVoiceMode === 'original_audio';
      const resp = await api<{ run: { id: string } }>('/candidate-runs/', {
        method: 'POST',
        json: {
          source_id: source.id,
          requirements: {
            count: isSeries ? Math.max(seriesPartsCount * 2, 6) : count,
            min_duration_s: minS,
            max_duration_s: maxS,
            intro_skip_s: introSkipS,
            outro_skip_s: outroSkipS,
            timeline_cuts: timelineCuts,
            tone: isSeries ? seriesFocusTone : (gen.form.tone || 'viral_hook'),
            narration_preference: isSeries
              ? (isOriginalVoice ? 'original_audio' : 'narrated')
              : (gen.form.narration_preference || 'any'),
            custom_instruction: isSeries
              ? (isOriginalVoice
                  ? 'Focus on finding high-suspense scenes with intense character dialogue or dramatic cliffhangers that leave viewers wanting the next part.'
                  : 'Focus on finding high-suspense moments suitable for multi-part series.')
              : (gen.form.custom_instruction || ''),
            // Store wizard mode so the correct Pick / Series Studio screen is
            // restored when the user navigates away and comes back.
            wizard_mode: mode,
          },
        },
      });
      setRunId(resp.run.id);
      autoFlow.current = true;
      setPhase('moments');
      await runs.refresh();
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void startMoments(),
      });
    }
  }

  async function generateSelected() {
    if (selectedIds.length === 0 || !source) return;
    setError(null);
    setBusy(true);
    try {
      const base = gen.build({ skipDuration: true }) ?? {};
      const cfg = { ...base, min_duration_s: minS, max_duration_s: maxS };
      const created: string[] = [];
      for (const candidateId of selectedIds) {
        const resp = await api<{ short: { id: string } }>('/shorts/', {
          method: 'POST',
          json: { candidate_id: candidateId, config: cfg },
        });
        created.push(resp.short.id);
      }
      setShortIds((prev) => [...prev, ...created]);
      setShortsMap({});
      setUsedCands((prev) => [...prev, ...selectedIds]);
      setSelectedIds([]);
      autoFlow.current = true;
      setPhase('generate');
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void generateSelected(),
      });
    } finally {
      setBusy(false);
    }
  }

  async function fetchHooksForCandidate(candId: string, partIndex: number, totalParts: number) {
    setLoadingHooksFor((prev) => ({ ...prev, [candId]: true }));
    setError(null);
    try {
      const resp = await api<{
        candidate_id: string;
        transcript_preview: string;
        source: 'ai' | 'heuristic';
        provider: string;
        model: string;
        fallback_reason: string | null;
        suggestions: Array<{ angle: string; headline: string; title: string; description_hook?: string }>;
      }>(`/candidates/${candId}/suggest-hooks`, {
        method: 'POST',
        json: {
          series_part: partIndex + 1,
          total_parts: totalParts,
          tone: gen.form.tone || 'viral_hook',
        },
      });
      if (resp && Array.isArray(resp.suggestions)) {
        setSeriesHookAngles((prev) => ({ ...prev, [candId]: resp.suggestions }));
        setHookProvenance((prev) => ({
          ...prev,
          [candId]: resp.source === 'ai'
            ? `AI suggestions · ${resp.provider} / ${resp.model}`
            : `Template suggestions · ${resp.fallback_reason ?? 'AI unavailable'}`,
        }));
        if (!seriesHookHeadline[candId] && resp.suggestions[0]?.headline) {
          setSeriesHookHeadline((prev) => ({ ...prev, [candId]: resp.suggestions[0].headline }));
        }
      }
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : 'Could not fetch AI hook suggestions',
        retry: () => void fetchHooksForCandidate(candId, partIndex, totalParts),
      });
    } finally {
      setLoadingHooksFor((prev) => ({ ...prev, [candId]: false }));
    }
  }

  const handleMusicUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      setMusicUploading(true);
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch(`${API_URL}/music/upload`, {
        method: 'POST',
        body: formData,
      });
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || 'Music upload failed');
      }
      const data = await res.json();
      const track = data.track;
      setCustomMusicList((prev) => [...prev, { id: track.id, title: track.title }]);
      setSeriesBgmTrack(track.id);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setMusicUploading(false);
      if (musicFileInputRef.current) musicFileInputRef.current.value = '';
    }
  };

  async function generateSeriesBatch(parts: Candidate[]) {
    if (!source || parts.length === 0) return;
    setError(null);
    setBusy(true);
    try {
      const base = gen.build({ skipDuration: true }) ?? {};
      const created: string[] = [];
      const isOriginalVoice = seriesVoiceMode === 'original_audio';
      const seriesId = crypto.randomUUID();
      for (let i = 0; i < parts.length; i++) {
        const c = parts[i];
        const partNum = i + 1;
        const headline = seriesHookDisabled
          ? ''
          : seriesHookHeadline[c.id] !== undefined
          ? seriesHookHeadline[c.id]
          : seriesHookAngles[c.id]?.[0]?.headline ||
            `PART ${partNum}`;
        const cfg = {
          ...base,
          hook_headline: headline,
          hook_x: gen.form.hook_x ?? 540,
          hook_y: gen.form.hook_y ?? 154,
          caption_y: gen.form.caption_y ?? 1420,
          captions_enabled: gen.form.captions_enabled ?? true,
          series_badge: seriesBadgeDisabled ? '' : `PART ${partNum}`,
          series_context: {
            series_id: seriesId,
            part: partNum,
            total_parts: parts.length,
            previous_excerpt: (parts[i - 1]?.text ?? '').slice(-1200),
            next_excerpt: (parts[i + 1]?.text ?? '').slice(0, 1200),
          },
          series_badge_x: gen.form.series_badge_x ?? 65,
          series_badge_y: gen.form.series_badge_y ?? 154,
          production_style: 'viral_hook',
          narration_preference: isOriginalVoice ? 'original_audio' : (gen.form.narration_preference ?? 'narrated'),
          source_audio_volume: isOriginalVoice ? 1.0 : (gen.form.source_audio_volume ?? 0.06),
          narration_audio_volume: isOriginalVoice ? 0.0 : (gen.form.narration_audio_volume ?? 1.0),
          bgm_volume: isOriginalVoice ? seriesBgmVolume : (gen.form.bgm_volume ?? 0.12),
          bgm_track: seriesBgmTrack !== 'auto' ? seriesBgmTrack : undefined,
          anti_copyright_shield: isOriginalVoice ? seriesAntiCopyrightShield : (gen.form.anti_copyright_shield ?? true),
          watermark_enabled: gen.form.watermark_enabled ?? true,
          watermark_x: gen.form.watermark_x ?? 12,
          watermark_y: gen.form.watermark_y ?? 663,
          watermark_w: gen.form.watermark_w ?? 140,
          watermark_opacity: gen.form.watermark_opacity ?? 0.6,
        };
        const resp = await api<{ short: { id: string } }>('/shorts/', {
          method: 'POST',
          json: { candidate_id: c.id, config: cfg },
        });
        created.push(resp.short.id);
      }
      setShortIds((prev) => [...prev, ...created]);
      setShortsMap({});
      setUsedCands((prev) => [...prev, ...parts.map((p) => p.id)]);
      autoFlow.current = true;
      setPhase('generate');
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void generateSeriesBatch(parts),
      });
    } finally {
      setBusy(false);
    }
  }

  async function retryShort(id: string) {
    setError(null);
    try {
      await api(`/shorts/${id}/retry`, { method: 'POST' });
      autoFlow.current = true;
      setPhase('generate');
      await refreshShorts();
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void retryShort(id),
      });
    }
  }

  async function retryAllFailed() {
    setError(null);
    try {
      await Promise.allSettled(
        failedShorts.map((f) => api(`/shorts/${f.id}/retry`, { method: 'POST' })),
      );
      autoFlow.current = true;
      setPhase('generate');
      await refreshShorts();
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: () => void retryAllFailed(),
      });
    }
  }

  /* Review (active Short = the one being reviewed from the queue) */
  const review: Review | null =
    activeShort?.review ?? activeShort?.meta?.review ?? null;
  const [checklist, setChecklist] = useState<Record<string, boolean>>({});
  const [changesText, setChangesText] = useState('');
  const checklistInitFor = useRef<string | null>(null);
  useEffect(() => {
    if (phase === 'review' && activeId && checklistInitFor.current !== activeId) {
      checklistInitFor.current = activeId;
      const s = shortsMap[activeId];
      const stored = s?.review?.checklist ?? s?.meta?.review?.checklist;
      const hasTrue = stored && Object.values(stored).some(Boolean);
      setChecklist(
        hasTrue
          ? { ...stored }
          : Object.fromEntries(CHECKLIST.map(([k]) => [k, true])),
      );
    }
  }, [phase, activeId, shortsMap]);
  const allChecked = CHECKLIST.every(([k]) => checklist[k]);

  async function approveShort() {
    if (!activeId) return;
    setError(null);
    setBusy(true);
    try {
      try {
        await api(`/shorts/${activeId}/review/start`, {
          method: 'POST',
          json: { reviewer: 'local-reviewer' },
        });
      } catch (e) {
        // Already past draft → the approve call below decides.
        if (!(e instanceof ApiError && e.status === 409)) throw e;
      }
      await api(`/shorts/${activeId}/review/approve`, {
        method: 'POST',
        json: { checklist, reviewer: 'local-reviewer' },
      });
      autoFlow.current = true;
      await refreshShorts(); // effect advances the queue or moves to done
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: null,
      });
    } finally {
      setBusy(false);
    }
  }

  async function requestChanges() {
    if (!activeId || !changesText.trim()) return;
    setError(null);
    setBusy(true);
    try {
      await api(`/shorts/${activeId}/review/request-changes`, {
        method: 'POST',
        json: {
          requested_changes: changesText.trim(),
          reviewer: 'local-reviewer',
        },
      });
      const resp = await api<{ short: { id: string } }>(
        `/shorts/${activeId}/regenerate`,
        { method: 'POST', json: { requested_changes: changesText.trim() } },
      );
      setShortIds((prev) => [...prev, resp.short.id]);
      checklistInitFor.current = null;
      setActiveShortId(null);
      setChangesText('');
      autoFlow.current = true;
      setPhase('generate');
    } catch (e) {
      setError({
        message: e instanceof Error ? e.message : String(e),
        retry: null,
      });
    } finally {
      setBusy(false);
    }
  }

  /* ── Timeline navigation ────────────────────────────────────────────────── */

  /** Which steps have the data they need to be worth opening. */
  const stepFlags = [
    true,                            // Upload — always
    source != null,                  // Configure
    source != null,                  // Analyze
    source != null,                  // Moments (start button offered if none)
    true,                            // Pick — always openable (guides if empty)
    shortIds.length > 0,             // Generate
    Object.values(shortsMap).some((s) => s.status === 'completed'), // Review
    shortIds.length > 0,             // Done
  ];

  const PHASE_BY_STEP: Phase[] = [
    'upload', 'configure', 'analyze', 'moments', 'pick',
    'generate', 'review', 'done',
  ];

  function jumpTo(step: number) {
    // Manual navigation pauses auto-advance so browsing doesn't bounce away.
    autoFlow.current = false;
    setError(null);
    setPhase(PHASE_BY_STEP[step]);
  }

  /* ── Render helpers ─────────────────────────────────────────────────────── */

  const stepError = error && (
    <ErrorState error={{ message: error.message }}
      onRetry={error.retry ? () => void error.retry?.() : undefined} />
  );

  function subtitleStep(data: SubtitleTracksResponse | null) {
    if (!data) {
      return sub.error ? (
        <p className="hint" style={{ color: 'var(--err)' }}>
          {sub.error}{' '}
          <button type="button" className="ghost sm" onClick={sub.reload}>retry</button>
        </p>
      ) : <p className="hint">Scanning this video for subtitles…</p>;
    }
    return <SubtitleTrackFields data={data} choice={choice} onChoice={setChoice} name="wizard-transcript" />;
  }

  /* ── Render ─────────────────────────────────────────────────────────────── */

  if (phase === null) return <Loading label="Checking where you left off…" />;

  return (
    <>
      <PageHeader
        title={
          isRenaming ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, maxWidth: 420 }}>
              <input
                value={renameValue}
                onChange={(e) => setRenameValue(e.target.value)}
                autoFocus
                maxLength={200}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void handleRename();
                  if (e.key === 'Escape') setIsRenaming(false);
                }}
              />
              <ActionButton onClick={handleRename} disabled={renameBusy || !renameValue.trim()}>
                Save
              </ActionButton>
              <button type="button" className="ghost" onClick={() => setIsRenaming(false)}>
                Cancel
              </button>
            </div>
          ) : (
            <span>{projectData.data?.name ?? 'Create a Short'}</span>
          )
        }
        subtitle={
          projectData.data
            ? `Project · ${projectData.data.name} — upload, configure, pick moments, and review.`
            : 'Upload → configure once → pick the moments → review. Leave anytime — come back and it reopens right here.'
        }
        actions={
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <Link className="secondary" href="/projects">
              ← All projects
            </Link>
            {!isRenaming && (
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  setRenameValue(projectData.data?.name ?? '');
                  setIsRenaming(true);
                }}
              >
                Rename
              </button>
            )}
            <button
              type="button"
              className="danger"
              onClick={() => {
                setDeleteError(null);
                setIsDeleting(true);
              }}
            >
              Delete project
            </button>
          </div>
        }
      />

      <Card>
        <Stepper phase={phase} hasSource={source != null}
          flags={stepFlags} onJump={jumpTo} />
      </Card>

      <div className="wizard">
        {packNotice && <div className="banner" role="status">{packNotice}</div>}
        {/* ── 0. Home / overview ────────────────────────────────────────── */}
        {phase === 'home' && (
          <Card title="Your project — pick up anywhere">
            <div className="btn-row" style={{ marginBottom: 12 }}>
              <button onClick={() => setPhase('upload')}>
                New Short — upload a video
              </button>
              {homeShorts.some((s) => s && s.status === 'completed' && s.review?.status !== 'approved' && s.review?.status !== 'rejected') && (
                <button
                  type="button"
                  onClick={() => router.push('/autopilot')}
                  style={{
                    background: 'linear-gradient(135deg, var(--accent) 0%, #3b82f6 100%)',
                    color: '#fff',
                    fontWeight: 700,
                  }}
                >
                  🚀 Review Ready Shorts in Autopilot →
                </button>
              )}
              <button className="ghost" onClick={() => {
                void homeSources.refresh();
                setHomeTick((t) => t + 1);
              }}>Refresh</button>
            </div>

            <h3 style={{ fontSize: 14, margin: '4px 0 8px' }}>Videos</h3>
            {!Array.isArray(homeSources.data) || homeSources.data.length === 0 ? (
              <EmptyState title="No videos yet"
                hint="Upload one above to start a Short." />
            ) : (
              <table style={{ fontSize: 12 }}>
                <thead>
                  <tr><th>File</th><th>Status</th><th>Shorts</th><th /></tr>
                </thead>
                <tbody>
                  {homeSources.data.map((s) => {
                    const n = (Array.isArray(homeShorts) ? homeShorts : []).filter((x) => x && x.source_id === s.id).length;
                    return (
                      <tr key={s.id}>
                        <td>{s.filename}</td>
                        <td><Badge status={s.status} /></td>
                        <td>{n > 0 ? `${n} Short${n !== 1 ? 's' : ''}` : '—'}</td>
                        <td>
                          <ActionButton onClick={() => void resumeFromSource(s)}>
                            Open
                          </ActionButton>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}

            <h3 style={{ fontSize: 14, margin: '16px 0 8px' }}>Shorts</h3>
            {!Array.isArray(homeShorts) || homeShorts.length === 0 ? (
              <p className="muted" style={{ fontSize: 12 }}>None yet.</p>
            ) : (
              <table style={{ fontSize: 12 }}>
                <thead>
                  <tr><th>Short</th><th>Generation</th><th>Review</th><th /></tr>
                </thead>
                <tbody>
                  {homeShorts
                    .slice()
                    .sort((a, b) => (b?.created_at || '').localeCompare(a?.created_at || ''))
                    .map((s) => (
                      <tr key={s.id}>
                        <td className="mono" title={s.id}>{s.id.slice(0, 8)}…</td>
                        <td><Badge status={s.status} /></td>
                        <td>{s.review ? <Badge status={s.review.status} /> : '—'}</td>
                        <td>
                          {s.status === 'completed' && s.review?.status !== 'approved' && s.review?.status !== 'rejected' ? (
                            <ActionButton onClick={() => router.push('/autopilot')}>
                              Review in Autopilot →
                            </ActionButton>
                          ) : (
                            <ActionButton onClick={() => void resumeFromSource(
                              (Array.isArray(homeSources.data) ? homeSources.data : []).find((x) => x && x.id === s.source_id)
                              ?? { id: s.source_id, project_id: projectId, filename: 'video', status: '', size_bytes: null, duration_s: null, created_at: s.created_at },
                              homeShorts,
                            )}>
                              Open
                            </ActionButton>
                          )}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            )}
          </Card>
        )}

        {/* ── 1. Upload ─────────────────────────────────────────────────── */}
        {phase === 'upload' && (
          <Card title="Step 1 · Upload your video">
            <div
              className={`dropzone${dragOver ? ' dragover' : ''}`}
              onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                if (e.dataTransfer.files?.[0]) setPicked(e.dataTransfer.files[0]);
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
                onChange={(e) => e.target.files?.[0] && setPicked(e.target.files[0])}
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
            <div className="btn-row" style={{ marginTop: 10 }}>
              <ActionButton onClick={uploadPicked}
                disabled={!picked || uploadStage !== 'idle'}>
                {uploadStage === 'uploading' ? 'Uploading…'
                  : uploadStage === 'processing' ? 'Verifying…'
                  : 'Upload and continue'}
              </ActionButton>
              <button className="ghost" onClick={() => {
                setPicked(null);
                void homeSources.refresh();
                setHomeTick((t) => t + 1);
                setPhase('home');
              }}>
                Cancel
              </button>
            </div>
            {uploadStage === 'uploading' && uploadProgress && (
              <div style={{ marginTop: 10 }}>
                <ProgressBar
                  fraction={uploadProgress.total > 0 ? uploadProgress.sent / uploadProgress.total : 0}
                />
                <div className="hint" style={{ marginTop: 4 }}>
                  Uploading {fmtBytes(uploadProgress.sent)} of {fmtBytes(uploadProgress.total)}
                </div>
              </div>
            )}
            {uploadStage === 'processing' && (
              <div className="hint" style={{ marginTop: 10 }}>
                Upload finished — server is hashing and verifying the video…
              </div>
            )}
          </Card>
        )}

        {/* ── 2. Configure (ONE screen) ─────────────────────────────────── */}
        {phase === 'configure' && source && (
          <Card title={`Step 2 · Configure — ${source.filename}`}>
            <fieldset className="gen-config-group">
              <legend>Transcript source</legend>
              {subtitleStep(sub.data)}
            </fieldset>

            {/* ── 1. Production Style & Format Matrix ─────────────────────── */}
            <fieldset className="gen-config-group">
              <legend>Production Style & Format</legend>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
                  gap: 10,
                  marginBottom: 14,
                }}
              >
                {WIZARD_STYLES.map((st) => {
                  const isSelected = selectedStyleId === st.id;
                  return (
                    <div
                      key={st.id}
                      onClick={() => handleSelectStyle(st)}
                      style={{
                        padding: '12px 14px',
                        borderRadius: 8,
                        cursor: 'pointer',
                        border: isSelected
                          ? '2px solid var(--accent)'
                          : '1px solid var(--border)',
                        background: isSelected
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-2)',
                        boxShadow: isSelected
                          ? '0 0 0 1px var(--accent)'
                          : 'none',
                        display: 'flex',
                        flexDirection: 'column',
                        justifyContent: 'space-between',
                        gap: 8,
                        transition: 'all 0.15s ease',
                      }}
                    >
                      <div>
                        <div
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            marginBottom: 4,
                          }}
                        >
                          <span
                            style={{
                              fontWeight: 700,
                              fontSize: 13,
                              color: isSelected ? 'var(--accent)' : 'inherit',
                            }}
                          >
                            {st.title}
                          </span>
                          <span
                            style={{
                              fontSize: 10,
                              fontWeight: 600,
                              padding: '2px 6px',
                              borderRadius: 4,
                              background: isSelected
                                ? 'var(--accent)'
                                : 'rgba(255, 255, 255, 0.08)',
                              color: isSelected ? '#ffffff' : 'var(--muted)',
                            }}
                          >
                            {isSelected ? '✓ Selected' : st.badge}
                          </span>
                        </div>
                        <p
                          style={{
                            fontSize: 11,
                            color: 'var(--muted)',
                            margin: '0 0 6px',
                            lineHeight: 1.4,
                          }}
                        >
                          {st.description}
                        </p>
                      </div>
                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                        {st.tags.map((tg) => (
                          <span
                            key={tg}
                            style={{
                              fontSize: 9.5,
                              padding: '1px 5px',
                              borderRadius: 3,
                              background: 'rgba(255,255,255,0.06)',
                              color: 'var(--muted)',
                            }}
                          >
                            {tg}
                          </span>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Contextual Options for Episodic Shorts Series */}
              {selectedStyleId === 'series' && (
                <div
                  style={{
                    padding: '14px 16px',
                    background: 'var(--panel-2)',
                    borderRadius: 8,
                    border: '1px solid var(--border)',
                  }}
                >
                  <div
                    style={{
                      fontWeight: 700,
                      fontSize: 13,
                      marginBottom: 10,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                    }}
                  >
                    <span>🎬 Episodic Shorts Series Discovery & Audio Settings</span>
                  </div>

                  {/* 1. Voice & Narration Mode */}
                  <div style={{ marginBottom: 14 }}>
                    <div style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 5 }}>
                      Voice & Narration Mode:
                    </div>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className={`btn btn-sm ${seriesVoiceMode === 'original_audio' ? 'btn-primary' : 'btn-subtle'}`}
                        style={{ fontSize: '0.8rem', padding: '4px 10px' }}
                        onClick={() => {
                          setSeriesVoiceMode('original_audio');
                          setSeriesBgmVolume(0.08);
                          gen.setForm((prev) => ({
                            ...prev,
                            narration_preference: 'original_audio',
                            source_audio_volume: 1.0,
                            narration_audio_volume: 0.0,
                            bgm_volume: 0.08,
                          }));
                        }}
                      >
                        🎙️ Original Voice (Clip Dialogue)
                      </button>
                      <button
                        type="button"
                        className={`btn btn-sm ${seriesVoiceMode === 'narrated' ? 'btn-primary' : 'btn-subtle'}`}
                        style={{ fontSize: '0.8rem', padding: '4px 10px' }}
                        onClick={() => {
                          setSeriesVoiceMode('narrated');
                          setSeriesBgmVolume(0.12);
                          gen.setForm((prev) => ({
                            ...prev,
                            narration_preference: 'narrated',
                            source_audio_volume: 0.06,
                            narration_audio_volume: 1.0,
                            bgm_volume: 0.12,
                          }));
                        }}
                      >
                        🤖 AI Voiceover Narration
                      </button>
                    </div>
                    <div className="hint" style={{ marginTop: 4 }}>
                      {seriesVoiceMode === 'original_audio'
                        ? '🎙️ Uses characters’ original spoken dialogue at 100% volume with animated subtitles. Recommended BGM is subtle ambient at 8%.'
                        : '🤖 Synthesizes an AI voiceover script and ducks background video audio.'}
                    </div>
                  </div>

                  {/* 2. Moments Discovery Focus */}
                  <div style={{ marginBottom: 14 }}>
                    <div style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 5 }}>
                      Moments Discovery Focus:
                    </div>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {[
                        { id: 'suspense_mystery', label: '⚡ Suspense & Cliffhangers (Recommended)', desc: 'Finds tense moments with cliffhanger breaks' },
                        { id: 'viral_hook', label: '🚀 Viral Hooks', desc: 'Finds high curiosity gap moments' },
                        { id: 'karma_downfall', label: '⚖️ Drama & Downfall', desc: 'Finds emotional peaks and turning points' },
                        { id: 'energetic', label: '🔥 High Energy Action', desc: 'Finds peak action and fast-paced sequences' },
                      ].map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          className={`chip ${seriesFocusTone === t.id ? 'active' : 'ghost'}`}
                          style={{ padding: '3px 8px', fontSize: 11 }}
                          onClick={() => setSeriesFocusTone(t.id)}
                          title={t.desc}
                        >
                          {t.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* 3. Parts count & Duration bounds */}
                  <div className="grid cols-3" style={{ maxWidth: 650, gap: 10 }}>
                    <div className="field">
                      <label htmlFor="wz-series-parts">Number of Parts</label>
                      <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
                        {[2, 3, 4, 5].map((n) => (
                          <button
                            key={n}
                            type="button"
                            className={`chip ${seriesPartsCount === n ? 'active' : 'ghost'}`}
                            style={{ padding: '3px 8px', fontSize: 11, fontWeight: 700 }}
                            onClick={() => setSeriesPartsCount(n)}
                          >
                            {n} Parts
                          </button>
                        ))}
                      </div>
                      <div className="hint" style={{ marginTop: 4 }}>
                        Sequential [PART 1], [PART 2]... generated in this project.
                      </div>
                    </div>
                    <div className="field">
                      <label htmlFor="wz-series-min">Min length per part (s)</label>
                      <input
                        id="wz-series-min"
                        type="number"
                        min={10}
                        max={179}
                        value={minS}
                        onChange={(e) => setMinS(Number(e.target.value))}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="wz-series-max">Max length per part (s)</label>
                      <input
                        id="wz-series-max"
                        type="number"
                        min={15}
                        max={180}
                        value={maxS}
                        onChange={(e) => setMaxS(Number(e.target.value))}
                      />
                    </div>
                  </div>
                  <div style={{ marginTop: 12, maxWidth: 720 }}>
                    <TimelineSectionEditor
                      cuts={timelineCuts}
                      onChange={handleTimelineCutsChange}
                      sourceDurationS={source?.duration_s}
                      sourceId={source?.id}
                    />
                  </div>

                  {/* 4. Audio Controls for Series */}
                  {seriesVoiceMode === 'original_audio' ? (
                    <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--border)' }}>
                      <div className="field" style={{ marginBottom: 10 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <label htmlFor="wz-series-bgm">
                            Subtle Background Music (BGM): {Math.round(seriesBgmVolume * 100)}%
                          </label>
                          <div style={{ display: 'flex', gap: 4 }}>
                            {[
                              { label: 'Mute (0%)', val: 0 },
                              { label: 'Subtle 8% (Recommended)', val: 0.08 },
                              { label: '12%', val: 0.12 },
                              { label: '15%', val: 0.15 },
                            ].map((preset) => (
                              <button
                                key={preset.val}
                                type="button"
                                className={`chip ${seriesBgmVolume === preset.val ? 'active' : 'ghost'}`}
                                style={{ padding: '1px 6px', fontSize: 10 }}
                                onClick={() => {
                                  setSeriesBgmVolume(preset.val);
                                  gen.setForm((prev) => ({ ...prev, bgm_volume: preset.val }));
                                }}
                              >
                                {preset.label}
                              </button>
                            ))}
                          </div>
                        </div>
                        <input
                          id="wz-series-bgm"
                          type="range"
                          min={0}
                          max={0.5}
                          step={0.01}
                          value={seriesBgmVolume}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setSeriesBgmVolume(val);
                            gen.setForm((prev) => ({ ...prev, bgm_volume: val }));
                          }}
                        />
                      </div>

                      {/* Anti-Copyright Dialogue Shield */}
                      <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontSize: 12, fontWeight: 600 }}>
                        <input
                          type="checkbox"
                          checked={seriesAntiCopyrightShield}
                          onChange={(e) => {
                            setSeriesAntiCopyrightShield(e.target.checked);
                            gen.setForm((prev) => ({ ...prev, anti_copyright_shield: e.target.checked }));
                          }}
                          style={{ width: 16, height: 16, cursor: 'pointer', accentColor: 'var(--accent)' }}
                        />
                        <span>🎚️ Dialogue Audio Processing (Default ON)</span>
                      </label>
                      <div className="hint" style={{ marginTop: 3, fontSize: 11, color: 'var(--muted)' }}>
                        Dialogue bandpass (180Hz–4kHz), synchronized playback-speed adjustment, and background-music ducking.
                      </div>
                    </div>
                  ) : (
                    <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--border)' }}>
                      <div className="grid cols-2" style={{ maxWidth: 650, gap: 10 }}>
                        <div className="field">
                          <label htmlFor="wz-series-voice">AI Voiceover Narrator</label>
                          <select
                            id="wz-series-voice"
                            value={gen.form.narration_voice}
                            onChange={(e) => gen.setForm((prev) => ({ ...prev, narration_voice: e.target.value }))}
                          >
                            <option value="">Server default</option>
                            {(gen.options?.voices ?? []).map((v) => (
                              <option key={v.id} value={v.id}>
                                {v.label}{v.language ? ` · ${v.language}` : ''}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="field">
                          <label htmlFor="wz-series-speed">
                            Speaking speed: {gen.form.speech_rate.toFixed(2)}x
                          </label>
                          <input
                            id="wz-series-speed"
                            type="range"
                            min={0.5}
                            max={2}
                            step={0.05}
                            value={gen.form.speech_rate}
                            onChange={(e) => gen.setForm((prev) => ({ ...prev, speech_rate: Number(e.target.value) }))}
                          />
                        </div>
                      </div>
                    </div>
                  )}

                  <div
                    style={{
                      marginTop: 12,
                      padding: '8px 10px',
                      background: 'rgba(99, 102, 241, 0.08)',
                      borderRadius: 6,
                      border: '1px dashed rgba(99, 102, 241, 0.3)',
                      fontSize: 11,
                      color: 'var(--muted)',
                      lineHeight: 1.45,
                    }}
                  >
                    💡 <strong>Two-Stage Series Production:</strong> After Whisper transcribes the video in Step 3, you will review the actual spoken dialogue for each part in Step 5, get AI-suggested viral hooks & titles, reposition elements on the live 9:16 canvas, and batch render all parts into this project.
                  </div>
                </div>
              )}

              {/* Contextual Options for Story Recap */}
              {selectedStyleId === 'recap' && (
                <div
                  style={{
                    padding: '12px 14px',
                    background: 'var(--panel-2)',
                    borderRadius: 8,
                    border: '1px solid var(--border)',
                  }}
                >
                  <div
                    style={{
                      fontWeight: 600,
                      fontSize: 12.5,
                      marginBottom: 8,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                    }}
                  >
                    <span>📖 Full Episode Story Recap Settings</span>
                  </div>
                  <div className="field" style={{ maxWidth: 220 }}>
                    <label htmlFor="wz-recap">Recap duration (s)</label>
                    <input
                      id="wz-recap"
                      type="number"
                      min={30}
                      max={180}
                      step={5}
                      value={recapS}
                      onChange={(e) => setRecapS(Number(e.target.value))}
                    />
                    <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
                      {[45, 60, 75, 90].map((s) => (
                        <button
                          key={s}
                          type="button"
                          className={`chip ${recapS === s ? 'active' : 'ghost'}`}
                          style={{ padding: '1px 5px', fontSize: 10 }}
                          onClick={() => setRecapS(s)}
                        >
                          {s}s
                        </button>
                      ))}
                    </div>
                  </div>

                  <div style={{ marginTop: 12, maxWidth: 720 }}>
                    <TimelineSectionEditor
                      cuts={timelineCuts}
                      onChange={handleTimelineCutsChange}
                      sourceDurationS={source?.duration_s}
                      sourceId={source?.id}
                    />
                  </div>
                </div>
              )}

              {/* Contextual Options for Production Pack */}
              {selectedStyleId === 'pack' && (
                <div
                  style={{
                    padding: '12px 14px',
                    background: 'var(--panel-2)',
                    borderRadius: 8,
                    border: '1px solid var(--border)',
                  }}
                >
                  <div
                    style={{
                      fontWeight: 600,
                      fontSize: 12.5,
                      marginBottom: 8,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                    }}
                  >
                    <span>📦 1-Click Omni-Production Pack Components</span>
                  </div>
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
                      gap: 8,
                      marginBottom: 10,
                    }}
                  >
                    {/* Hindi Moments */}
                    <div
                      style={{
                        padding: '6px 8px',
                        border: includeHindiMoments
                          ? '1px solid var(--accent)'
                          : '1px solid var(--border)',
                        borderRadius: 6,
                        background: includeHindiMoments
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-1)',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                        }}
                      >
                        <label
                          style={{
                            fontWeight: 600,
                            fontSize: 11.5,
                            cursor: 'pointer',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={includeHindiMoments}
                            onChange={(e) => setIncludeHindiMoments(e.target.checked)}
                          />
                          🇮🇳 Hindi Moments
                        </label>
                        {includeHindiMoments && (
                          <div style={{ display: 'flex', gap: 3 }}>
                            {[3, 5, 8].map((n) => (
                              <button
                                key={n}
                                type="button"
                                className={`chip ${hindiMomentsCount === n ? 'active' : 'ghost'}`}
                                style={{ padding: '1px 5px', fontSize: 10 }}
                                onClick={() => setHindiMomentsCount(n)}
                              >
                                {n}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* English Moments */}
                    <div
                      style={{
                        padding: '6px 8px',
                        border: includeEnglishMoments
                          ? '1px solid var(--accent)'
                          : '1px solid var(--border)',
                        borderRadius: 6,
                        background: includeEnglishMoments
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-1)',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                        }}
                      >
                        <label
                          style={{
                            fontWeight: 600,
                            fontSize: 11.5,
                            cursor: 'pointer',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={includeEnglishMoments}
                            onChange={(e) => setIncludeEnglishMoments(e.target.checked)}
                          />
                          🇬🇧 English Moments
                        </label>
                        {includeEnglishMoments && (
                          <div style={{ display: 'flex', gap: 3 }}>
                            {[3, 5, 8].map((n) => (
                              <button
                                key={n}
                                type="button"
                                className={`chip ${englishMomentsCount === n ? 'active' : 'ghost'}`}
                                style={{ padding: '1px 5px', fontSize: 10 }}
                                onClick={() => setEnglishMomentsCount(n)}
                              >
                                {n}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Hindi Recap */}
                    <div
                      style={{
                        padding: '6px 8px',
                        border: includeHindiRecap
                          ? '1px solid var(--accent)'
                          : '1px solid var(--border)',
                        borderRadius: 6,
                        background: includeHindiRecap
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-1)',
                      }}
                    >
                      <label
                        style={{
                          fontWeight: 600,
                          fontSize: 11.5,
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 6,
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={includeHindiRecap}
                          onChange={(e) => setIncludeHindiRecap(e.target.checked)}
                        />
                        🇮🇳 Hindi Recap (1x)
                      </label>
                    </div>

                    {/* English Recap */}
                    <div
                      style={{
                        padding: '6px 8px',
                        border: includeEnglishRecap
                          ? '1px solid var(--accent)'
                          : '1px solid var(--border)',
                        borderRadius: 6,
                        background: includeEnglishRecap
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-1)',
                      }}
                    >
                      <label
                        style={{
                          fontWeight: 600,
                          fontSize: 11.5,
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 6,
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={includeEnglishRecap}
                          onChange={(e) => setIncludeEnglishRecap(e.target.checked)}
                        />
                        🇬🇧 English Recap (1x)
                      </label>
                    </div>

                    {/* Dialogues */}
                    <div
                      style={{
                        padding: '6px 8px',
                        border: includeDialogues
                          ? '1px solid var(--accent)'
                          : '1px solid var(--border)',
                        borderRadius: 6,
                        background: includeDialogues
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-1)',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                        }}
                      >
                        <label
                          style={{
                            fontWeight: 600,
                            fontSize: 11.5,
                            cursor: 'pointer',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={includeDialogues}
                            onChange={(e) => setIncludeDialogues(e.target.checked)}
                          />
                          💬 Dialogues
                        </label>
                        {includeDialogues && (
                          <div style={{ display: 'flex', gap: 3 }}>
                            {[1, 2, 3].map((n) => (
                              <button
                                key={n}
                                type="button"
                                className={`chip ${dialoguesCount === n ? 'active' : 'ghost'}`}
                                style={{ padding: '1px 5px', fontSize: 10 }}
                                onClick={() => setDialoguesCount(n)}
                              >
                                {n}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Promo Teasers */}
                    <div
                      style={{
                        padding: '6px 8px',
                        border: includeTeasers
                          ? '1px solid var(--accent)'
                          : '1px solid var(--border)',
                        borderRadius: 6,
                        background: includeTeasers
                          ? 'rgba(99, 102, 241, 0.08)'
                          : 'var(--panel-1)',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                        }}
                      >
                        <label
                          style={{
                            fontWeight: 600,
                            fontSize: 11.5,
                            cursor: 'pointer',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={includeTeasers}
                            onChange={(e) => setIncludeTeasers(e.target.checked)}
                          />
                          🎬 Promo Teasers
                        </label>
                        {includeTeasers && (
                          <div style={{ display: 'flex', gap: 3 }}>
                            {[1, 2, 3].map((n) => (
                              <button
                                key={n}
                                type="button"
                                className={`chip ${teasersCount === n ? 'active' : 'ghost'}`}
                                style={{ padding: '1px 5px', fontSize: 10 }}
                                onClick={() => setTeasersCount(n)}
                              >
                                {n}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="field" style={{ marginTop: 8, maxWidth: 220 }}>
                    <label htmlFor="wz-recap">Recap duration (s)</label>
                    <input
                      id="wz-recap"
                      type="number"
                      min={30}
                      max={180}
                      step={5}
                      value={recapS}
                      onChange={(e) => setRecapS(Number(e.target.value))}
                    />
                  </div>

                  <div style={{ marginTop: 12, maxWidth: 720 }}>
                    <TimelineSectionEditor
                      cuts={timelineCuts}
                      onChange={handleTimelineCutsChange}
                      sourceDurationS={source?.duration_s}
                      sourceId={source?.id}
                    />
                  </div>

                  <div className="grid cols-2" style={{ marginTop: 8, maxWidth: 650, gap: 12 }}>
                    <div className="field">
                      <label htmlFor="wz-pack-hi-voice">🇮🇳 Hindi Voice</label>
                      <select
                        id="wz-pack-hi-voice"
                        value={hindiVoice}
                        onChange={(e) => setHindiVoice(e.target.value)}
                      >
                        <option value="">Auto (Pratham - Male, Hindi)</option>
                        {(gen.options?.voices ?? [])
                          .filter((v) => (v.language ?? '') === 'hi')
                          .map((v) => (
                            <option key={v.id} value={v.id}>
                              {v.label}
                            </option>
                          ))}
                      </select>
                    </div>
                    <div className="field">
                      <label htmlFor="wz-pack-en-voice">🇬🇧 English Voice</label>
                      <select
                        id="wz-pack-en-voice"
                        value={englishVoice}
                        onChange={(e) => setEnglishVoice(e.target.value)}
                      >
                        <option value="">Auto (Ryan - Male, English)</option>
                        {(gen.options?.voices ?? [])
                          .filter((v) => (v.language ?? '') === 'en')
                          .map((v) => (
                            <option key={v.id} value={v.id}>
                              {v.label}
                            </option>
                          ))}
                      </select>
                    </div>
                  </div>
                </div>
              )}



              {/* Contextual Options for Moments / Highlights Styles */}
              {(selectedStyleId === 'viral_hook' ||
                selectedStyleId === 'story_drama' ||
                selectedStyleId === 'anime_recap' ||
                selectedStyleId === 'custom') && (
                <div
                  style={{
                    padding: '12px 14px',
                    background: 'var(--panel-2)',
                    borderRadius: 8,
                    border: '1px solid var(--border)',
                  }}
                >
                  <div
                    style={{
                      fontWeight: 600,
                      fontSize: 12.5,
                      marginBottom: 8,
                    }}
                  >
                    ✨ Moments Discovery Bounds
                  </div>
                  <div className="grid cols-3">
                    <div className="field">
                      <label htmlFor="wz-count">Candidates to find</label>
                      <input
                        id="wz-count"
                        type="number"
                        min={1}
                        max={50}
                        value={count}
                        onChange={(e) => setCount(Number(e.target.value))}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="wz-min">Min length (s)</label>
                      <input
                        id="wz-min"
                        type="number"
                        min={1}
                        max={179}
                        value={minS}
                        onChange={(e) => setMinS(Number(e.target.value))}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="wz-max">Max length (s)</label>
                      <input
                        id="wz-max"
                        type="number"
                        min={2}
                        max={180}
                        value={maxS}
                        onChange={(e) => setMaxS(Number(e.target.value))}
                      />
                    </div>
                  </div>
                  <div style={{ marginTop: 12, maxWidth: 720 }}>
                    <TimelineSectionEditor
                      cuts={timelineCuts}
                      onChange={handleTimelineCutsChange}
                      sourceDurationS={source?.duration_s}
                      sourceId={source?.id}
                    />
                  </div>
                </div>
              )}
            </fieldset>

            {/* ── 2. Framing, Voice & Audio Settings ─────────────────────── */}
            <fieldset className="gen-config-group">
              <legend>
                {selectedStyleId === 'pack' || selectedStyleId === 'series'
                  ? 'Framing & Channel Branding'
                  : selectedStyleId === 'recap'
                  ? 'Framing, Narrator Voice & Audio Mixing'
                  : 'Framing, Voice & Audio Settings'}
              </legend>
              {gen.optionsLoading && <p className="hint">Loading options…</p>}
              <GenerateConfigFields
                form={gen.form}
                onChange={gen.setForm}
                options={gen.options}
                showDuration={false}
                showProductionStyle={false}
                showViralRetention={false}
                showFraming={true}
                showNarration={selectedStyleId !== 'pack' && selectedStyleId !== 'series'}
                showTone={false}
                showAudio={selectedStyleId !== 'pack' && selectedStyleId !== 'series'}
                allowOriginalVoice={selectedStyleId !== 'recap'}
                showShield={selectedStyleId !== 'recap' && gen.form.narration_preference === 'original_audio'}
                durationHint="Length and skip boundaries are configured in the style settings above."
              />
            </fieldset>

            {gen.error && (
              <p className="hint" style={{ color: 'var(--err)' }}>{gen.error}</p>
            )}
            {stepError}
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button onClick={() => void startConfigure()}
                disabled={busy || gen.error != null || ((mode === 'highlights' || mode === 'series') && minS >= maxS) || (mode === 'pack' && packTotalCount <= 0)}>
                {busy ? 'Starting…'
                  : mode === 'pack' ? `🚀 Generate Production Pack (${packTotalCount} Shorts)`
                  : mode === 'series' ? `🎬 Discover Moments for Series (${seriesPartsCount} Parts)`
                  : mode === 'recap' ? '📖 Generate Episode Recap' : '✨ Find Highlight Moments'}
              </button>
              <button className="ghost" onClick={() => setPhase('home')}
                disabled={busy}>
                Save and exit
              </button>
            </div>
          </Card>
        )}

        {/* ── 3. Analyze ────────────────────────────────────────────────── */}
        {phase === 'analyze' && (
          <Card title="Step 3 · Analyzing the video">
            <p className="muted" style={{ marginTop: 0 }}>
              Transcribing the chosen transcript source, detecting scenes and
              extracting metadata. This runs automatically — the next step
              starts the moment it finishes. You can leave this page; coming
              back reopens it.
            </p>
            {analysis.data && Array.isArray(analysis.data.stages) ? (
              <table style={{ fontSize: 12, width: '100%' }}>
                <thead>
                  <tr><th>Stage</th><th>Status</th><th>Progress</th></tr>
                </thead>
                <tbody>
                  {analysis.data.stages.map((st) => (
                    <tr key={st.stage}>
                      <td>{st.stage.replace(/[._]+/g, ' ')}</td>
                      <td><Badge status={st.status ?? 'not_started'} /></td>
                      <td style={{ minWidth: 120 }}>
                        {st.status === 'RUNNING'
                          ? <ProgressBar fraction={st.progress} />
                          : <span className="muted">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Loading label="Queuing analysis…" />
            )}
            {analysis.data && Array.isArray(analysis.data.stages) && !analysis.data.stages.some(
              (s) => s?.status === 'PENDING' || s?.status === 'RUNNING',
            ) && (!analysis.data.stages.some((s) => s?.status === 'COMPLETED')
              || analysis.data.stages.some((s) => s?.status === 'FAILED')) && (
              <div className="btn-row" style={{ marginTop: 10 }}>
                <button onClick={() => void startAnalyze()} disabled={busy}>
                  Run analysis
                </button>
              </div>
            )}
            {stepError}
          </Card>
        )}

        {/* ── 4. Moments ────────────────────────────────────────────────── */}
        {phase === 'moments' && (
          <Card title="Step 4 · Finding the best moments">
            <p className="muted" style={{ marginTop: 0 }}>
              The AI is scoring segments and ranking the strongest candidates.
            </p>
            {Array.isArray(runs.data) && runs.data.length > 0 ? (
              <table style={{ fontSize: 12 }}>
                <tbody>
                  {(runId
                    ? runs.data.filter((r) => r && r.id === runId)
                    : runs.data.slice(0, 1)
                  ).map((r) => (
                    <tr key={r.id}>
                      <td>Moment run</td>
                      <td><Badge status={r.status} /></td>
                      <td>{!RUN_DONE.has(r.status) && <ProgressBar fraction={0.5} />}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <>
                <EmptyState title="No moments run yet"
                  hint="This video has no highlight-candidate run (an episode-recap run doesn't produce candidates). Start one to rank the best moments." />
                <div className="btn-row" style={{ marginTop: 10 }}>
                  <button onClick={() => void startMoments()} disabled={busy}>
                    Start moments run ({count} candidates, {minS}–{maxS}s)
                  </button>
                </div>
              </>
            )}
            {stepError}
          </Card>
        )}

        {/* ── 5. Pick / Series Studio ──────────────────────────────────── */}
        {phase === 'pick' && (
          <Card
            title={
              mode === 'series'
                ? `Step 5 · 🎬 Episodic Shorts Series Studio — ${source?.filename || ''}`
                : 'Step 5 · Pick the moments to turn into Shorts'
            }
          >
            {mode === 'series' ? (
              <div>
                {/* Header & Mode Switcher Bar */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 14,
                    padding: '10px 14px',
                    background: 'var(--panel-2)',
                    borderRadius: 8,
                    border: '1px solid var(--border)',
                    flexWrap: 'wrap',
                    gap: 10,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 13, fontWeight: 700 }}>
                      🎬 Series Multi-Part Studio
                    </span>
                    <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                      <span style={{ fontSize: 11, color: 'var(--muted)' }}>Parts:</span>
                      {[2, 3, 4, 5].map((n) => (
                        <button
                          key={n}
                          type="button"
                          className={`chip ${seriesPartsCount === n ? 'active' : 'ghost'}`}
                          style={{ padding: '2px 7px', fontSize: 10.5, fontWeight: 700 }}
                          onClick={() => setSeriesPartsCount(n)}
                        >
                          {n}
                        </button>
                      ))}
                    </div>

                    {/* Audio & Voice Mode Selector */}
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                        borderLeft: '1px solid var(--border)',
                        paddingLeft: 10,
                        marginLeft: 4,
                      }}
                    >
                      <span style={{ fontSize: 11, color: 'var(--muted)' }}>Voice:</span>
                      <button
                        type="button"
                        className={`chip ${seriesVoiceMode === 'original_audio' ? 'active' : 'ghost'}`}
                        style={{ padding: '2px 8px', fontSize: 11, fontWeight: 700 }}
                        onClick={() => {
                          setSeriesVoiceMode('original_audio');
                          setSeriesBgmVolume(0.08);
                        }}
                        title="Keep characters' original voices & dialogue, word-by-word subtitles, and subtle 8% ambient BGM"
                      >
                        🎙️ Original Voice
                      </button>
                      <button
                        type="button"
                        className={`chip ${seriesVoiceMode === 'narrated' ? 'active' : 'ghost'}`}
                        style={{ padding: '2px 8px', fontSize: 11, fontWeight: 700 }}
                        onClick={() => {
                          setSeriesVoiceMode('narrated');
                          setSeriesBgmVolume(0.12);
                        }}
                        title="Generate synthesized AI voiceover narration"
                      >
                        🤖 AI Voiceover
                      </button>
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <button
                      type="button"
                      className="ghost sm"
                      onClick={() => setMode('highlights')}
                      title="Switch to standard individual moment checkboxes"
                    >
                      Switch to Individual List Mode
                    </button>
                  </div>
                </div>

                {/* Audio Strategy, BGM & Anti-Copyright Protection Suite */}
                <div
                  style={{
                    padding: '12px 14px',
                    marginBottom: 14,
                    background: seriesVoiceMode === 'original_audio' ? 'rgba(59, 130, 246, 0.08)' : 'var(--panel-2)',
                    border: seriesVoiceMode === 'original_audio' ? '1px solid rgba(59, 130, 246, 0.3)' : '1px solid var(--border)',
                    borderRadius: 8,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                  }}
                >
                  {/* Top row: Mode + Anti-Copyright Shield Toggle */}
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      flexWrap: 'wrap',
                      gap: 10,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <span style={{ fontSize: 16 }}>
                        {seriesVoiceMode === 'original_audio' ? '🎙️' : '🤖'}
                      </span>
                      <div>
                        <div style={{ fontSize: 12, fontWeight: 700 }}>
                          {seriesVoiceMode === 'original_audio'
                            ? 'Original Character Voice & Spoken Dialogue'
                            : 'AI Voiceover Narration Mode'}
                        </div>
                        <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 2 }}>
                          {seriesVoiceMode === 'original_audio'
                            ? 'Source dialogue plays at 100% volume with synchronized dynamic subtitles.'
                            : 'Synthesized AI narrator voiceover with ducked source audio.'}
                        </div>
                      </div>
                    </div>

                    {/* Anti-Copyright Dialogue Shield Toggle (Default ON, user toggleable) */}
                    <label
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 8,
                        cursor: 'pointer',
                        background: seriesAntiCopyrightShield ? 'rgba(16, 185, 129, 0.12)' : 'rgba(239, 68, 68, 0.1)',
                        border: seriesAntiCopyrightShield ? '1px solid rgba(16, 185, 129, 0.35)' : '1px solid rgba(239, 68, 68, 0.3)',
                        borderRadius: 6,
                        padding: '5px 10px',
                        fontSize: 11.5,
                        fontWeight: 600,
                        color: seriesAntiCopyrightShield ? '#10b981' : 'var(--muted)',
                      }}
                      title="Applies a dialogue bandpass, synchronized playback-speed adjustment and background-music ducking."
                    >
                      <input
                        type="checkbox"
                        checked={seriesAntiCopyrightShield}
                        onChange={(e) => setSeriesAntiCopyrightShield(e.target.checked)}
                        style={{ width: 15, height: 15, cursor: 'pointer', accentColor: '#10b981' }}
                      />
                      <span>🎚️ Dialogue Audio Processing {seriesAntiCopyrightShield ? '(ON)' : '(OFF)'}</span>
                    </label>
                  </div>

                  {/* Middle row: Royalty-free BGM Track Selector + Custom Upload */}
                  <div
                    style={{
                      paddingTop: 8,
                      borderTop: '1px solid var(--border)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      flexWrap: 'wrap',
                      gap: 8,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 11, fontWeight: 600, color: 'var(--muted)' }}>
                        🎵 Background Music:
                      </span>
                      {[
                        { id: 'auto', label: '🤖 Auto (AI Mood Match)', title: 'AI automatically selects best track based on scene tension' },
                        { id: 'suspense_dark_drone', label: '⚡ Dark Tension', title: 'Deep sub-bass drone for suspense and cliffhangers' },
                        { id: 'suspense_ticking_pulse', label: '⏱️ Ticking Pulse', title: 'Rhythmic pulse driving urgency' },
                        { id: 'drama_melancholy_pad', label: '🎭 Drama Pad', title: 'Melancholy emotion pad' },
                        { id: 'action_driving_synth', label: '🔥 Action Synth', title: 'Driving synth rhythm' },
                        { id: 'neutral_warm_lofi', label: '☕ Warm Lo-Fi', title: 'Subtle ambient lofi bed' },
                      ].map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          className={`chip ${seriesBgmTrack === t.id ? 'active' : 'ghost'}`}
                          style={{ padding: '2px 7px', fontSize: 10.5 }}
                          onClick={() => setSeriesBgmTrack(t.id)}
                          title={t.title}
                        >
                          {t.label}
                        </button>
                      ))}

                      {/* Custom Uploaded Music Tracks */}
                      {customMusicList.map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          className={`chip ${seriesBgmTrack === t.id ? 'active' : 'ghost'}`}
                          style={{ padding: '2px 7px', fontSize: 10.5, borderColor: '#8b5cf6' }}
                          onClick={() => setSeriesBgmTrack(t.id)}
                          title="Custom uploaded royalty-free audio"
                        >
                          🎵 {t.title}
                        </button>
                      ))}

                      {/* Upload MP3 Button */}
                      <button
                        type="button"
                        className="chip ghost"
                        style={{ padding: '2px 8px', fontSize: 10.5, borderStyle: 'dashed' }}
                        disabled={musicUploading}
                        onClick={() => musicFileInputRef.current?.click()}
                        title="Upload your own royalty-free MP3 or WAV audio track"
                      >
                        {musicUploading ? '⏳ Uploading...' : '⬆️ Upload MP3...'}
                      </button>
                      <input
                        type="file"
                        ref={musicFileInputRef}
                        accept="audio/*"
                        style={{ display: 'none' }}
                        onChange={handleMusicUpload}
                      />
                    </div>

                    {/* Volume Controls */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ fontSize: 11, color: 'var(--muted)' }}>
                        Volume: <strong style={{ color: 'var(--text)' }}>{Math.round(seriesBgmVolume * 100)}%</strong>
                      </span>
                      <div style={{ display: 'flex', gap: 3 }}>
                        <button
                          type="button"
                          className={`chip ${seriesBgmVolume === 0 ? 'active' : 'ghost'}`}
                          style={{ padding: '2px 6px', fontSize: 10 }}
                          onClick={() => setSeriesBgmVolume(0)}
                          title="Pure original audio only, no background music"
                        >
                          Mute
                        </button>
                        <button
                          type="button"
                          className={`chip ${seriesBgmVolume === 0.08 ? 'active' : 'ghost'}`}
                          style={{ padding: '2px 6px', fontSize: 10, fontWeight: 700 }}
                          onClick={() => setSeriesBgmVolume(0.08)}
                          title="Recommended subtle ambient suspense at 8% volume"
                        >
                          8% (Rec)
                        </button>
                        <button
                          type="button"
                          className={`chip ${seriesBgmVolume === 0.15 ? 'active' : 'ghost'}`}
                          style={{ padding: '2px 6px', fontSize: 10 }}
                          onClick={() => setSeriesBgmVolume(0.15)}
                          title="15% volume"
                        >
                          15%
                        </button>
                      </div>
                    </div>
                  </div>

                  {/* Shield Status Note */}
                  <div style={{ fontSize: 10.5, color: 'var(--muted)', display: 'flex', alignItems: 'center', gap: 6 }}>
                    {seriesAntiCopyrightShield ? (
                      <span style={{ color: '#10b981' }}>
                        ✓ Shield Active: Bandpass filter (180Hz–4kHz) suppresses background score + 1.008x micro-tempo shift disrupts Content ID matching + BGM dynamic sidechain ducking.
                      </span>
                    ) : (
                      <span style={{ color: '#f59e0b' }}>
                        ⚠️ Shield Disabled: Original audio rendered unperturbed. Content ID algorithms may match commercial soundtracks.
                      </span>
                    )}
                  </div>
                </div>

                {/* Body: when no selectable candidates */}
                {(Array.isArray(candidates) ? candidates : []).filter((c) => c && SELECTABLE.has(c.status)).length === 0 ? (
                  <>
        <EmptyState
          title="No available moments from this search"
          hint="This search found no unused ranked moments. Previously generated scenes may be excluded. Run a new moments search or adjust the duration and timeline cuts."
        />
                    <div className="btn-row" style={{ marginTop: 10 }}>
                      <button onClick={() => void startMoments()} disabled={busy || !source}>
                        Find moments now ({seriesPartsCount} parts, {minS}–{maxS}s)
                      </button>
                    </div>
                  </>
                ) : (
                  (() => {
                    const pickable = (Array.isArray(candidates) ? candidates : [])
                      .filter((c) => c && SELECTABLE.has(c.status))
                      .sort(
                        (a, b) =>
                          (b._runAt ?? '').localeCompare(a._runAt ?? '') ||
                          (a.rank ?? 99) - (b.rank ?? 99)
                      );
                    const seriesParts = pickable.slice(0, seriesPartsCount);
                    const activeCand =
                      seriesParts.find((p) => p.id === seriesPreviewCandidateId) ?? seriesParts[0];
                    const activeIndex = seriesParts.findIndex((p) => p.id === activeCand?.id);
                    const activeHookText = seriesHookDisabled
                      ? ''
                      : activeCand
                      ? seriesHookHeadline[activeCand.id] !== undefined
                        ? seriesHookHeadline[activeCand.id]
                        : seriesHookAngles[activeCand.id]?.[0]?.headline ||
                          `PART ${activeIndex >= 0 ? activeIndex + 1 : 1} OF ${seriesParts.length}`
                      : 'WAIT FOR THE END 💀';
                    const activeBadgeText = seriesBadgeDisabled
                      ? ''
                      : `PART ${activeIndex >= 0 ? activeIndex + 1 : 1}`;

                    return (
                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: 'minmax(320px, 1.35fr) minmax(280px, 1fr)',
                          gap: 18,
                          alignItems: 'start',
                        }}
                      >
                        {/* ── Left Column: Parts Dialogue & AI Hook Generation ── */}
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                          <div style={{ fontSize: 12, color: 'var(--muted)', lineHeight: 1.4 }}>
                            Review the verbatim dialogue transcribed by Whisper for each sequential
                            part. Click <strong>✨ AI Suggest Hook & Title</strong> to generate viral
                            hook angles and titles based on the scene dialogue.
                          </div>

                          {seriesParts.map((cand, idx) => {
                            const partNum = idx + 1;
                            const isPreviewActive = cand.id === activeCand?.id;
                            const hookText = seriesHookHeadline[cand.id] ?? '';
                            const angles = seriesHookAngles[cand.id] ?? [];
                            const isLoadingHook = loadingHooksFor[cand.id] ?? false;

                            return (
                              <div
                                key={cand.id}
                                style={{
                                  padding: '14px 16px',
                                  borderRadius: 8,
                                  background: isPreviewActive
                                    ? 'rgba(99, 102, 241, 0.07)'
                                    : 'var(--panel-2)',
                                  border: isPreviewActive
                                    ? '2px solid var(--accent, #6366f1)'
                                    : '1px solid var(--border)',
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: 10,
                                  transition: 'all 0.15s ease',
                                }}
                              >
                                {/* Part Header */}
                                <div
                                  style={{
                                    display: 'flex',
                                    justifyContent: 'space-between',
                                    alignItems: 'center',
                                    flexWrap: 'wrap',
                                    gap: 6,
                                  }}
                                >
                                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                    <span
                                      style={{
                                        fontSize: 11,
                                        fontWeight: 800,
                                        padding: '2px 8px',
                                        borderRadius: 4,
                                        background: '#FFE600',
                                        color: '#000',
                                        letterSpacing: 0.5,
                                      }}
                                    >
                                      PART {partNum}
                                    </span>
                                    <span style={{ fontSize: 12, fontWeight: 700 }}>
                                      {cand.start_s.toFixed(0)}s–{cand.end_s.toFixed(0)}s ({cand.duration_s.toFixed(0)}s)
                                    </span>
                                    <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>
                                      Rank #{cand.rank ?? '—'}
                                    </span>
                                  </div>

                                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                                    <button
                                      type="button"
                                      className={`chip ${isPreviewActive ? 'active' : 'ghost'}`}
                                      style={{ padding: '2px 8px', fontSize: 10.5 }}
                                      onClick={() => setSeriesPreviewCandidateId(cand.id)}
                                    >
                                      {isPreviewActive ? '👁️ In Preview' : '👁️ Preview on Canvas'}
                                    </button>
                                  </div>
                                </div>

                                {/* Spoken Dialogue Transcript Box */}
                                <div
                                  style={{
                                    background: 'rgba(0, 0, 0, 0.25)',
                                    borderRadius: 6,
                                    border: '1px solid rgba(255, 255, 255, 0.08)',
                                    padding: '8px 10px',
                                  }}
                                >
                                  <div
                                    style={{
                                      fontSize: 10,
                                      fontWeight: 700,
                                      textTransform: 'uppercase',
                                      color: 'var(--muted)',
                                      marginBottom: 4,
                                      letterSpacing: 0.3,
                                    }}
                                  >
                                    🗣️ Scene Spoken Dialogue (Whisper Transcript)
                                  </div>
                                  <div
                                    style={{
                                      fontSize: 12,
                                      lineHeight: 1.45,
                                      color: 'var(--text, #e2e8f0)',
                                      maxHeight: 85,
                                      overflowY: 'auto',
                                    }}
                                  >
                                    {cand.text ? (
                                      <span>&ldquo;{cand.text}&rdquo;</span>
                                    ) : (
                                      <em style={{ color: 'var(--muted)' }}>No dialogue speech detected in this scene.</em>
                                    )}
                                  </div>
                                </div>

                                {/* AI Hook & Title Suggestions */}
                                <div>
                                  {hookProvenance[cand.id] && (
                                    <p className="muted" role="status" style={{ fontSize: 11 }}>
                                      {hookProvenance[cand.id]}
                                    </p>
                                  )}
                                  <div
                                    style={{
                                      display: 'flex',
                                      justifyContent: 'space-between',
                                      alignItems: 'center',
                                      marginBottom: 6,
                                    }}
                                  >
                                    <label style={{ fontSize: 11, fontWeight: 700, color: 'var(--muted)' }}>
                                      Top Viral Hook Headline:
                                    </label>
                                    <button
                                      type="button"
                                      onClick={() => void fetchHooksForCandidate(cand.id, idx, seriesParts.length)}
                                      disabled={isLoadingHook}
                                      style={{
                                        padding: '3px 8px',
                                        fontSize: 11,
                                        fontWeight: 700,
                                        borderRadius: 4,
                                        background: 'linear-gradient(135deg, #ec4899 0%, #8b5cf6 100%)',
                                        color: '#fff',
                                        border: 'none',
                                        cursor: isLoadingHook ? 'not-allowed' : 'pointer',
                                        display: 'flex',
                                        alignItems: 'center',
                                        gap: 4,
                                      }}
                                    >
                                      {isLoadingHook ? 'Generating Hooks…' : '✨ AI Suggest Hook & Title'}
                                    </button>
                                  </div>

                                  {/* Clickable AI Suggestion Chips */}
                                  {angles.length > 0 && (
                                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 8 }}>
                                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 6 }}>
                                        {angles.map((ang) => {
                                          const isSelectedAngle = hookText === ang.headline;
                                          return (
                                            <button
                                              key={ang.angle}
                                              type="button"
                                              onClick={() => {
                                                setSeriesHookHeadline((prev) => ({ ...prev, [cand.id]: ang.headline }));
                                                setSeriesPreviewCandidateId(cand.id);
                                              }}
                                              style={{
                                                padding: '6px 8px',
                                                borderRadius: 6,
                                                textAlign: 'left',
                                                border: isSelectedAngle
                                                  ? '1.5px solid #FFE600'
                                                  : '1px solid var(--border)',
                                                background: isSelectedAngle
                                                  ? 'rgba(255, 230, 0, 0.12)'
                                                  : 'var(--surface-2, rgba(255,255,255,0.03))',
                                                cursor: 'pointer',
                                                display: 'flex',
                                                flexDirection: 'column',
                                                gap: 2,
                                              }}
                                            >
                                              <span style={{ fontSize: 9.5, fontWeight: 800, color: '#ec4899', textTransform: 'uppercase' }}>
                                                {ang.angle}
                                              </span>
                                              <span style={{ fontSize: 11, fontWeight: 700, color: isSelectedAngle ? '#FFE600' : 'inherit' }}>
                                                {ang.headline}
                                              </span>
                                            </button>
                                          );
                                        })}
                                      </div>
                                      {angles[0]?.title && (
                                        <div style={{ fontSize: 10.5, color: 'var(--muted)', background: 'rgba(255,255,255,0.02)', padding: '4px 6px', borderRadius: 4 }}>
                                          📺 Suggested Title: <strong style={{ color: '#38bdf8' }}>{angles[0].title}</strong>
                                        </div>
                                      )}
                                    </div>
                                  )}

                                  {/* Hook Headline Input Field */}
                                  <input
                                    type="text"
                                    value={hookText}
                                    placeholder={`e.g. WAIT TILL THE END 💀 or [PART ${partNum}]`}
                                    onChange={(e) => {
                                      const val = e.target.value;
                                      setSeriesHookDisabled(false);
                                      setSeriesHookHeadline((prev) => ({ ...prev, [cand.id]: val }));
                                      setSeriesPreviewCandidateId(cand.id);
                                    }}
                                    style={{
                                      width: '100%',
                                      padding: '6px 10px',
                                      fontSize: 12,
                                      fontWeight: 600,
                                      borderRadius: 6,
                                      border: '1px solid var(--border)',
                                      background: 'var(--surface, rgba(0,0,0,0.3))',
                                    }}
                                  />
                                </div>
                              </div>
                            );
                          })}
                        </div>

                        {/* ── Right Column: Sticky Live Canvas Preview & Drag-and-Drop ── */}
                        <div
                          style={{
                            position: 'sticky',
                            top: 20,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 12,
                          }}
                        >
                          <div
                            style={{
                              padding: '8px 12px',
                              background: 'rgba(99, 102, 241, 0.1)',
                              borderRadius: 6,
                              border: '1px solid rgba(99, 102, 241, 0.3)',
                              fontSize: 11,
                              color: '#a5b4fc',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                            }}
                          >
                            <span>
                              Previewing: <strong>{activeBadgeText || 'Canvas'}</strong>
                            </span>
                            <span style={{ fontSize: 10, color: 'var(--muted)' }}>
                              Shared branding applied to all parts
                            </span>
                          </div>

                          <WatermarkPositioner
                            logoUrl={gen.options?.branding?.logo_url ?? undefined}
                            channelName={gen.options?.branding?.channel_title ?? 'My Channel'}
                            coords={{
                              x: gen.form.watermark_x ?? 12,
                              y: gen.form.watermark_y ?? 663,
                              w: gen.form.watermark_w ?? 140,
                              opacity: gen.form.watermark_opacity ?? 0.6,
                            }}
                            onChange={(coords) => {
                              gen.setForm((prev) => ({
                                ...prev,
                                watermark_x: coords.x,
                                watermark_y: coords.y,
                                watermark_w: coords.w,
                                watermark_opacity: coords.opacity,
                              }));
                            }}
                            enabled={gen.form.watermark_enabled ?? true}
                            onToggleEnabled={(en) => {
                              gen.setForm((prev) => ({ ...prev, watermark_enabled: en }));
                            }}
                            onDeleteLogo={() => {
                              gen.setForm((prev) => ({ ...prev, watermark_enabled: false }));
                            }}
                            framing={gen.form.render_framing ?? 'centered'}
                            hookHeadline={activeHookText}
                            hookX={gen.form.hook_x ?? 540}
                            hookY={gen.form.hook_y ?? 154}
                            onHookPosChange={(x, y) => {
                              gen.setForm((prev) => ({ ...prev, hook_x: x, hook_y: y }));
                            }}
                            onHookYChange={(y) => {
                              gen.setForm((prev) => ({ ...prev, hook_y: y }));
                            }}
                            onDeleteHookHeadline={() => {
                              setSeriesHookDisabled(true);
                              if (activeCand) {
                                setSeriesHookHeadline((prev) => ({ ...prev, [activeCand.id]: '' }));
                              }
                            }}
                            onAddHookHeadline={() => {
                              setSeriesHookDisabled(false);
                              if (activeCand) {
                                const restored =
                                  seriesHookAngles[activeCand.id]?.[0]?.headline || 'VIRAL MOMENT';
                                setSeriesHookHeadline((prev) => ({ ...prev, [activeCand.id]: restored }));
                              }
                            }}
                            captionY={gen.form.caption_y ?? 1420}
                            onCaptionYChange={(y) => {
                              gen.setForm((prev) => ({ ...prev, caption_y: y }));
                            }}
                            captionEnabled={gen.form.captions_enabled ?? true}
                            onToggleCaptionEnabled={(en) => {
                              gen.setForm((prev) => ({ ...prev, captions_enabled: en }));
                            }}
                            onDeleteCaption={() => {
                              gen.setForm((prev) => ({ ...prev, captions_enabled: false }));
                            }}
                            seriesBadge={activeBadgeText}
                            seriesBadgeX={gen.form.series_badge_x ?? 65}
                            seriesBadgeY={gen.form.series_badge_y ?? 154}
                            onSeriesBadgePosChange={(x, y) => {
                              gen.setForm((prev) => ({ ...prev, series_badge_x: x, series_badge_y: y }));
                            }}
                            onDeleteSeriesBadge={() => {
                              setSeriesBadgeDisabled(true);
                            }}
                            onAddSeriesBadge={() => {
                              setSeriesBadgeDisabled(false);
                            }}
                          />
                        </div>
                      </div>
                    );
                  })()
                )}

                {/* Series Bottom Action Bar */}
                {stepError}
                <div className="btn-row" style={{ marginTop: 16 }}>
                  {(() => {
                    const pickable = (Array.isArray(candidates) ? candidates : [])
                      .filter((c) => c && SELECTABLE.has(c.status))
                      .sort(
                        (a, b) =>
                          (b._runAt ?? '').localeCompare(a._runAt ?? '') ||
                          (a.rank ?? 99) - (b.rank ?? 99)
                      );
                    const seriesParts = pickable.slice(0, seriesPartsCount);

                    return (
                      <button
                        onClick={() => void generateSeriesBatch(seriesParts)}
                        disabled={busy || seriesParts.length === 0}
                        style={{
                          background: 'linear-gradient(135deg, var(--accent) 0%, #3b82f6 100%)',
                          color: '#fff',
                          fontWeight: 700,
                          padding: '9px 18px',
                          fontSize: 13,
                        }}
                      >
                        {busy
                          ? 'Starting Series Generation…'
                          : `🚀 Generate Complete Series (${seriesParts.length} Parts)`}
                      </button>
                    );
                  })()}
                  <button
                    className="ghost"
                    onClick={() => void startMoments()}
                    disabled={busy || !source}
                  >
                    Find more moments
                  </button>
                  <button className="ghost" onClick={() => setPhase('home')} disabled={busy}>
                    Save and exit
                  </button>
                </div>
              </div>
            ) : (
              /* Existing Standard Highlight Candidate Pick UI (Untouched!) */
              <>
                <p className="muted" style={{ marginTop: 0 }}>
                  Tick any number of candidates — one Short is generated per tick.
                </p>
                {(Array.isArray(candidates) ? candidates : []).filter((c) => c && SELECTABLE.has(c.status)).length === 0 ? (
                  <>
                    <EmptyState title="No candidates to pick"
                      hint="This video has no ranked highlight candidates yet (an episode-recap run doesn't produce any). Run a moments search to rank the best segments, then tick any number of them here." />
                    <div className="btn-row" style={{ marginTop: 10 }}>
                      <button onClick={() => void startMoments()} disabled={busy || !source}>
                        Find moments now ({count} candidates, {minS}–{maxS}s)
                      </button>
                    </div>
                  </>
                ) : (
                  <div className="wizard-pick">
                    {(() => {
                      const pickable = (Array.isArray(candidates) ? candidates : [])
                        .filter((c) => c && SELECTABLE.has(c.status))
                        .sort((a, b) =>
                          (b._runAt ?? '').localeCompare(a._runAt ?? '')
                          || (a.rank ?? 99) - (b.rank ?? 99));
                      const newest = pickable.length > 0 ? pickable[0]._runAt : null;
                      const used = new Set([
                        ...usedCands,
                        ...Object.values(shortsMap || {})
                          .map((s) => s?.candidate_id)
                          .filter(Boolean) as string[],
                      ]);
                      let dividerShown = false;
                      return pickable.map((c) => {
                        const older = newest != null && c._runAt !== newest;
                        const showDivider = older && !dividerShown;
                        if (showDivider) dividerShown = true;
                        const on = selectedIds.includes(c.id);
                        return (
                          <Fragment key={c.id}>
                            {showDivider && (
                              <div className="hint" style={{ marginTop: 8 }}>
                                From earlier runs — badged ones already became a
                                Short; ticking again makes another Short from the
                                same moment.
                              </div>
                            )}
                            <label
                              className={`wizard-pick-row${on ? ' selected' : ''}`}>
                              <input type="checkbox" checked={on}
                                onChange={(e) => setSelectedIds((prev) =>
                                  e.target.checked
                                    ? [...prev, c.id]
                                    : prev.filter((x) => x !== c.id))} />
                              <span className="wizard-pick-rank mono">#{c.rank ?? '—'}</span>
                              <span style={{ minWidth: 110 }}>
                                {c.final_score != null
                                  ? <ScoreBar value={c.final_score} label="score" />
                                  : '—'}
                              </span>
                              <Chip>{c.start_s.toFixed(0)}–{c.end_s.toFixed(0)}s · {c.duration_s.toFixed(0)}s</Chip>
                              {used.has(c.id) && <Chip>Short exists</Chip>}
                              <span className="wizard-pick-text">
                                {c.text.slice(0, 140)}{c.text.length > 140 ? '…' : ''}
                                {c.ai_evaluation?.reasoning && (
                                  <span className="muted"> — {c.ai_evaluation.reasoning.slice(0, 90)}</span>
                                )}
                              </span>
                            </label>
                          </Fragment>
                        );
                      });
                    })()}
                  </div>
                )}
                {stepError}
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button onClick={() => void generateSelected()}
                    disabled={busy || selectedIds.length === 0}>
                    {busy ? 'Starting…'
                      : `Generate ${selectedIds.length || ''} Short${selectedIds.length === 1 ? '' : 's'}`}
                  </button>
                  <button className="ghost" onClick={() => void startMoments()}
                    disabled={busy || !source}
                    title="Run a fresh moments search; its candidates are added below">
                    Find more moments
                  </button>
                  <button className="ghost" onClick={() => setPhase('home')} disabled={busy}>
                    Save and exit
                  </button>
                </div>
              </>
            )}
          </Card>
        )}

        {/* ── 6. Generate (per-Short live rows) ─────────────────────────── */}
        {phase === 'generate' && (
          <Card title={`Step 6 · Generating ${shortIds.length} Short${shortIds.length !== 1 ? 's' : ''}`}>
            <p className="muted" style={{ marginTop: 0 }}>
              Narration → speech → edit → captions → render. The review step
              opens automatically when they complete. Safe to close this page.
            </p>
            {failedShorts.length > 0 && (
              <div
                className="hint"
                style={{
                  color: 'var(--err)',
                  background: 'rgba(239, 68, 68, 0.08)',
                  border: '1px solid rgba(239, 68, 68, 0.25)',
                  borderRadius: 'var(--radius)',
                  padding: '8px 12px',
                  marginBottom: 12,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 8,
                }}
              >
                <span>
                  ⚠️ {failedShorts.length} Short(s) failed during generation.
                </span>
                <button
                  className="sm"
                  style={{ background: 'var(--err)', borderColor: 'var(--err)' }}
                  onClick={() => void retryAllFailed()}
                >
                  Retry all failed ({failedShorts.length})
                </button>
              </div>
            )}
            {shortIds.length === 0 ? <Loading label="Starting generation…" /> : (
              <table style={{ fontSize: 12 }}>
                <thead>
                  <tr><th>Short</th><th>Status</th><th>Detail</th></tr>
                </thead>
                <tbody>
                  {(Array.isArray(shortIds) ? shortIds : []).map((id, i) => {
                    const s = shortsMap[id];
                    return (
                      <tr key={id}>
                        <td className="mono" title={id}>#{i + 1} · {id.slice(0, 8)}…</td>
                        <td><Badge status={s?.status ?? 'pending'} /></td>
                        <td className="muted">
                          {s?.error
                            ? <span style={{ color: 'var(--err)' }}>{s.error.split('\n')[0]}</span>
                            : s && SHORT_DONE.has(s.status) ? 'done' : 'working…'}
                          {s && s.status === 'failed' && (
                            <button className="ghost sm" style={{ marginLeft: 8 }}
                              onClick={() => void retryShort(id)}>retry</button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            {stepError}
            <div className="btn-row" style={{ marginTop: 14 }}>
              {reviewable.length > 0 && (
                <button
                  style={{
                    background: 'linear-gradient(135deg, var(--accent) 0%, #3b82f6 100%)',
                    color: '#fff',
                    fontWeight: 700,
                  }}
                  onClick={() => router.push('/autopilot')}
                >
                  🚀 Review in Autopilot Hub ({reviewable.length} ready) →
                </button>
              )}
              {failedShorts.length > 0 && (
                <button className="secondary" onClick={() => void retryAllFailed()}>
                  Retry all failed ({failedShorts.length})
                </button>
              )}
              <button
                className="ghost"
                onClick={() => {
                  void homeSources.refresh();
                  setHomeTick((t) => t + 1);
                  setPhase('home');
                }}
              >
                Back to overview
              </button>
            </div>
          </Card>
        )}

        {/* ── 7. Review queue ───────────────────────────────────────────── */}
        {phase === 'review' && (
          <Card title={`Step 7 · Review${shortIds.length > 1 ? ` — ${reviewable.length} left` : ''}`}>
            <div
              style={{
                background: 'linear-gradient(135deg, rgba(59, 130, 246, 0.12) 0%, rgba(139, 92, 246, 0.12) 100%)',
                border: '1px solid rgba(59, 130, 246, 0.35)',
                borderRadius: 'var(--radius)',
                padding: '12px 16px',
                marginBottom: 14,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: 12,
              }}
            >
              <div>
                <strong style={{ fontSize: 13, color: 'var(--text)' }}>Centralized Autopilot Review Hub</strong>
                <p style={{ margin: '3px 0 0', fontSize: 12, color: 'var(--text-2)' }}>
                  All rendered shorts are reviewed in the central Autopilot Hub with video previews, metadata editing, approval, and 3-per-day release scheduling.
                </p>
              </div>
              <button
                type="button"
                onClick={() => router.push('/autopilot')}
                style={{
                  background: 'linear-gradient(135deg, var(--accent) 0%, #3b82f6 100%)',
                  color: '#fff',
                  fontWeight: 700,
                  fontSize: 12,
                  padding: '6px 14px',
                }}
              >
                Open Autopilot Review Hub →
              </button>
            </div>

            {(Array.isArray(failedShorts) ? failedShorts : []).length > 0 && (
              <div className="hint" style={{ color: 'var(--err)', marginBottom: 10 }}>
                {failedShorts.length} Short(s) failed generation:{' '}
                {(Array.isArray(failedShorts) ? failedShorts : []).map((f) => (
                  <span key={f.id} className="mono">
                    {f.id.slice(0, 8)}…{' '}
                    <button className="ghost sm" onClick={() => void retryShort(f.id)}>retry</button>{' '}
                  </span>
                ))}
              </div>
            )}
            {!activeShort ? (
              idsKey && idsKey.split(',').every((id) => shortsMap[id]) ? (
                <p className="muted" style={{ marginTop: 0 }}>
                  Every Short in this flow is already reviewed. Jump to
                  <strong> Pick</strong> on the timeline to generate more, or
                  save and exit.
                </p>
              ) : (
                <Loading label="Checking your Shorts…" />
              )
            ) : (
              <>
                {reviewable.length > 1 && (
                  <div className="btn-row" style={{ marginBottom: 10 }}>
                    {(Array.isArray(reviewable) ? reviewable : []).map((id, i) => (
                      <button key={id}
                        className={id === activeId ? '' : 'secondary'}
                        onClick={() => setActiveShortId(id)}>
                        Short #{shortIds.indexOf(id) + 1}
                        {id === activeId ? '' : ` (${i + 1})`}
                      </button>
                    ))}
                  </div>
                )}
                <video
                  key={activeShort.id}
                  controls
                  playsInline
                  style={{ width: '100%', maxHeight: 420, background: '#000', borderRadius: 'var(--radius-lg)' }}
                  src={mediaUrl(`/shorts/${activeShort.id}/media/video`)}
                />
                <h3 style={{ fontSize: 14, margin: '14px 0 8px' }}>Quality checklist</h3>
                <div className="wizard-checklist">
                  {CHECKLIST.map(([key, label]) => (
                    <label key={key} className="field">
                      <input type="checkbox" checked={!!checklist[key]}
                        onChange={(e) =>
                          setChecklist({ ...checklist, [key]: e.target.checked })} />
                      {' '}{label}
                    </label>
                  ))}
                </div>
                {stepError}
                <div className="btn-row" style={{ marginTop: 12, flexWrap: 'wrap', gap: 8 }}>
                  <button
                    type="button"
                    onClick={() => router.push('/autopilot')}
                    style={{
                      background: 'linear-gradient(135deg, var(--ok) 0%, #15803d 100%)',
                      color: '#fff',
                      fontWeight: 700,
                    }}
                  >
                    🚀 Review &amp; Schedule in Autopilot →
                  </button>
                  <button onClick={() => void approveShort()}
                    disabled={busy || !allChecked}
                    title={allChecked ? 'Approve this Short' : 'Uncheck anything that looks wrong first'}>
                    {busy ? 'Working…' : `Quick Approve ✓${reviewable.length > 1 ? ` (${reviewable.length - 1} next)` : ''}`}
                  </button>
                  <div className="field" style={{ flex: 1, minWidth: 220, margin: 0 }}>
                    <input type="text" value={changesText}
                      placeholder="What should change? (for a regenerate)"
                      onChange={(e) => setChangesText(e.target.value)} />
                  </div>
                  <button className="secondary"
                    onClick={() => void requestChanges()}
                    disabled={busy || !changesText.trim()}>
                    Request changes &amp; regenerate
                  </button>
                  <Link className="btn ghost" href={`/shorts/${activeShort.id}`}>
                    Full review page
                  </Link>
                </div>
              </>
            )}
            <div className="btn-row" style={{ marginTop: 14 }}>
              {runId && (Array.isArray(candidates) ? candidates : []).some((c) => c && SELECTABLE.has(c.status)) && (
                <button className="secondary" onClick={() => setPhase('pick')}>
                  Generate more from this run
                </button>
              )}
              <button className="ghost" onClick={() => {
                void homeSources.refresh();
                setHomeTick((t) => t + 1);
                setPhase('home');
              }}>
                Save and exit
              </button>
            </div>
          </Card>
        )}

        {/* ── 8. Done ───────────────────────────────────────────────────── */}
        {phase === 'done' && (
          <Card title="Step 8 · Done 🎉">
            {shortIds.length === 0 ? (
              <p className="muted">No Shorts in this flow.</p>
            ) : (
              <table style={{ fontSize: 12 }}>
                <thead>
                  <tr><th>Short</th><th>Review</th><th /></tr>
                </thead>
                <tbody>
                  {(Array.isArray(shortIds) ? shortIds : []).map((id) => {
                    const s = shortsMap[id];
                    return (
                      <tr key={id}>
                        <td className="mono" title={id}>{id.slice(0, 8)}…</td>
                        <td>{s?.review ? <Badge status={s.review.status} />
                          : <Badge status={s?.status ?? 'pending'} />}</td>
                        <td className="btn-row">
                          <a className="btn sm" href={mediaUrl(`/shorts/${id}/media/video?download=1`)}>
                            Download
                          </a>
                          <Link className="btn sm secondary" href={`/shorts/${id}`}>
                            Open (publish, versions, notes)
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            <div className="btn-row" style={{ marginTop: 14 }}>
              {runId && (Array.isArray(candidates) ? candidates : []).some((c) => c && SELECTABLE.has(c.status)) && (
                <button className="secondary" onClick={() => setPhase('pick')}>
                  Generate more from this run
                </button>
              )}
              <button onClick={resetAll}>Create another (new video)</button>
              <button className="ghost" onClick={() => {
                void homeSources.refresh();
                setHomeTick((t) => t + 1);
                setPhase('home');
              }}>
                Back to overview
              </button>
            </div>
            <p className="hint" style={{ marginTop: 8 }}>
              Approved Shorts can be published from their pages.
            </p>
          </Card>
        )}
      </div>

      <ConfirmProjectDelete
        project={isDeleting ? activeProjectSummary : null}
        error={deleteError}
        busy={deleteBusy}
        onCancel={() => {
          if (!deleteBusy) setIsDeleting(false);
        }}
        onConfirm={handleDeleteProject}
      />
    </>
  );
}
