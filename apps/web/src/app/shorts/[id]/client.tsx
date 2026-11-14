"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { Details } from "@/components/ui";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type ReviewChecklist = {
  narration_clear: boolean;
  narration_matches_moment: boolean;
  hook_strong: boolean;
  captions_readable: boolean;
  captions_safe_area: boolean;
  framing_ok: boolean;
  thumbnail_ok: boolean;
  audio_balanced: boolean;
  no_render_errors: boolean;
  duration_ok: boolean;
  requirements_met: boolean;
};

type ReviewNote = {
  category: string;
  text: string;
};

type Review = {
  status: string;
  reviewer: string;
  created_at: string;
  updated_at: string;
  reviewed_at: string | null;
  reason: string;
  requested_changes: string;
  notes: string;
  note_items: ReviewNote[];
  checklist: ReviewChecklist;
  approved_at: string | null;
  rating: number | null;
};

type Version = {
  version_number: number;
  parent_short_id: string | null;
  lineage: string[];
};

type DirectorShot = {
  shot_id: string;
  source_start_s: number;
  source_end_s: number;
  purpose: string;
  crop_strategy: string;
  punch_in_scale: number;
  transition_out: string;
  rationale: string;
};

type DirectorPlan = {
  schema_version: number;
  plan_id: string;
  hook: string;
  story_arc: string;
  payoff: string;
  ending: string;
  shots: DirectorShot[];
  default_crop: string;
  planned_duration_s: number;
  provider: string;
  model: string;
  prompt_id: string;
  prompt_version: number;
};

type Short = {
  id: string;
  project_id: string;
  candidate_id: string;
  status: string;
  error: string | null;
  narration: Record<string, unknown> | null;
  output_path: string | null;
  narration_fingerprint: string | null;
  tts_fingerprint: string | null;
  audio_fingerprint: string | null;
  render_fingerprint: string | null;
  meta: {
    validation?: Record<string, unknown>;
    captions?: Record<string, unknown>;
    thumbnail?: Record<string, unknown>;
    review?: Review;
    version?: Version;
    director_plan?: DirectorPlan;
    director_fingerprint?: string;
    title?: string;
    description?: string;
    tags?: string[];
    metadata?: YouTubeMetadataProvenance;
    music_credit?: { title: string; license: string; attribution: string };
    music_status?: string;
  } | null;
  created_at: string;
  updated_at: string;
};

type Publishable = {
  publishable: boolean;
  reasons: string[];
};

type YouTubeConnection = {
  status: string;
  /** "fake" = in-package simulator (nothing reaches YouTube), "google" = real. */
  client_mode?: string;
  channel_id?: string | null;
  channel_title?: string | null;
  channel_thumbnail_url?: string | null;
  connected_at?: string | null;
};

type YouTubeUpload = {
  id: string;
  short_id: string;
  status: string;
  youtube_video_id?: string | null;
  title?: string | null;
  privacy_status?: string | null;
  failure_reason?: string | null;
  error_kind?: string | null;
  thumbnail_status?: string | null;
  thumbnail_error?: string | null;
  created_at?: string | null;
};

type YouTubeMetadataProvenance = {
  state: string;
  error?: string | null;
  provider?: string | null;
  model?: string | null;
  prompt_id?: string | null;
  prompt_version?: number | null;
  at?: string | null;
  job_id?: string | null;
};

type YouTubeMetadata = {
  title: string | null;
  description: string | null;
  tags: string[];
  pinned_comment?: string | null;
  state: string; // none | queued | generated | manual | error
  error: string | null;
  provider: string | null;
  model: string | null;
  prompt_id: string | null;
  prompt_version: number | null;
  at: string | null;
  job_state: string | null;
};

type YouTubeSchedule = {
  id: string;
  short_id: string;
  version_number: number;
  youtube_video_id?: string | null;
  state: string;
  scheduled_at_utc: string;
  timezone: string;
  privacy_status: string;
  title?: string | null;
  failure_reason?: string | null;
  error_kind?: string | null;
  published_at?: string | null;
};

const ACTIVE_SCHEDULE_STATES = [
  "scheduled",
  "paused",
  "processing",
  "retry_wait",
  "awaiting_publish",
];

/** Convert a wall-clock time in an IANA zone to UTC (two refinement
 * passes handle DST). Purely a UI preview — the SERVER is authoritative
 * and never trusts these values. */
function zonedWallTimeToUtc(
  dateStr: string,
  timeStr: string,
  tz: string,
): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(
    `${dateStr}T${timeStr}`,
  );
  if (!m) return null;
  const wallMs = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  if (Number.isNaN(wallMs)) return null;
  let fmt: Intl.DateTimeFormat;
  try {
    fmt = new Intl.DateTimeFormat("en-GB", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    });
  } catch {
    return null; // unknown zone — dialog shows it as invalid
  }
  const partsToMs = (d: Date) => {
    const g = (t: string) =>
      fmt.formatToParts(d).find((x) => x.type === t)?.value ?? "0";
    return Date.UTC(+g("year"), +g("month") - 1, +g("day"), +g("hour"), +g("minute"));
  };
  let ts = wallMs;
  for (let i = 0; i < 2; i++) {
    ts += wallMs - partsToMs(new Date(ts));
  }
  return new Date(ts);
}

type ShortVersions = Short[];

// ---------------------------------------------------------------------------
// API helpers
// ---------------------------------------------------------------------------

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, init);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(
      `${res.status}: ${(body as { detail?: string }).detail ?? "request failed"}`,
    );
  }
  return body as T;
}

async function patch<T>(path: string, body: unknown): Promise<T> {
  return api<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const REVIEW_STATUS_LABELS: Record<string, string> = {
  ready_for_review: "Ready for Review",
  reviewing: "In Review",
  needs_changes: "Needs Changes",
  approved: "Approved",
  rejected: "Rejected",
};

const CHECKLIST_LABELS: Record<keyof ReviewChecklist, string> = {
  narration_clear: "Narration clear",
  narration_matches_moment: "Narration matches moment",
  hook_strong: "Hook is strong",
  captions_readable: "Captions readable",
  captions_safe_area: "Captions in safe area",
  framing_ok: "Framing correct",
  thumbnail_ok: "Thumbnail good",
  audio_balanced: "Audio balanced",
  no_render_errors: "No render errors",
  duration_ok: "Duration correct",
  requirements_met: "Requirements met",
};

const NOTE_CATEGORIES = [
  "hook",
  "narration",
  "timing",
  "captions",
  "framing",
  "thumbnail",
  "overall",
] as const;

// ---------------------------------------------------------------------------
// Checklist component
// ---------------------------------------------------------------------------

function ChecklistEditor({
  checklist,
  disabled,
  onChange,
}: {
  checklist: ReviewChecklist;
  disabled: boolean;
  onChange: (c: ReviewChecklist) => void;
}) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
      {(Object.keys(CHECKLIST_LABELS) as Array<keyof ReviewChecklist>).map(
        (key) => (
          <label
            key={key}
            style={{ fontSize: 13, cursor: disabled ? "default" : "pointer" }}
          >
            <input
              type="checkbox"
              checked={!!checklist[key]}
              disabled={disabled}
              onChange={(e) =>
                onChange({ ...checklist, [key]: e.target.checked })
              }
            />{" "}
            {CHECKLIST_LABELS[key]}
          </label>
        ),
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Note items editor
// ---------------------------------------------------------------------------

function NoteItemsEditor({
  items,
  onChange,
}: {
  items: ReviewNote[];
  onChange: (items: ReviewNote[]) => void;
}) {
  const add = () => {
    onChange([...items, { category: "overall", text: "" }]);
  };
  const remove = (i: number) => {
    onChange(items.filter((_, idx) => idx !== i));
  };
  const update = (i: number, patch: Partial<ReviewNote>) => {
    const next = items.map((n, idx) => (idx === i ? { ...n, ...patch } : n));
    onChange(next);
  };
  return (
    <div>
      {items.map((n, i) => (
        <div
          key={i}
          style={{
            display: "grid",
            gridTemplateColumns: "auto 1fr auto",
            gap: 6,
            marginBottom: 6,
          }}
        >
          <select
            value={n.category}
            onChange={(e) => update(i, { category: e.target.value })}
            style={{ fontSize: 13 }}
          >
            {NOTE_CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={n.text}
            onChange={(e) => update(i, { text: e.target.value })}
            placeholder="Note text"
            style={{ fontSize: 13, width: "100%" }}
          />
          <button onClick={() => remove(i)} style={{ color: 'var(--err)' }}>
            ×
          </button>
        </div>
      ))}
      <button onClick={add} style={{ fontSize: 13 }}>
        + Add note
      </button>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Review status badge
// ---------------------------------------------------------------------------

function StatusBadge({ review }: { review: Review | null }) {
  const cls = review ? `badge ${review.status === "approved" ? "ok" : review.status === "rejected" ? "err" : review.status === "needs_changes" ? "warn" : "info"}` : "badge muted";
  return <span className={cls}>{review ? (REVIEW_STATUS_LABELS[review.status] ?? review.status) : "—"}</span>;
}

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

type QueueItem = {
  id: string;
  created_at: string;
  review?: { status?: string } | null;
  meta?: { review?: { status?: string } | null } | null;
};

export default function ShortDetailClient({
  shortId,
  initialShort,
}: {
  shortId: string;
  initialShort: Short;
}) {
  const [short, setShort] = useState<Short>(initialShort);
  const [versions, setVersions] = useState<ShortVersions | null>(null);
  const [publishable, setPublishable] = useState<Publishable | null>(null);
  const [queue, setQueue] = useState<QueueItem[] | null>(null);
  const [tab, setTab] = useState<"review" | "script" | "versions">("review");
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Local form state for actions
  const [rejectReason, setRejectReason] = useState("");
  const [requestChangesText, setRequestChangesText] = useState("");
  const [formNotes, setFormNotes] = useState("");
  const [formNoteItems, setFormNoteItems] = useState<ReviewNote[]>([]);
  const [formRating, setFormRating] = useState<number | null>(null);
  const [checklist, setChecklist] = useState<ReviewChecklist>(() => ({
    narration_clear: false,
    narration_matches_moment: false,
    hook_strong: false,
    captions_readable: false,
    captions_safe_area: false,
    framing_ok: false,
    thumbnail_ok: false,
    audio_balanced: false,
    no_render_errors: false,
    duration_ok: false,
    requirements_met: false,
  }));

  // Edit script
  const [scriptSegments, setScriptSegments] = useState<string[]>([]);
  const [editError, setEditError] = useState<string | null>(null);

  const review = short.meta?.review ?? null;

  const queueItems = queue ?? [];
  const queueIndex = queueItems.findIndex((s) => s.id === shortId);
  const queueTotal = queueItems.length;
  const queueReviewed = queueItems.filter((s) => {
    const st = s.review?.status ?? s.meta?.review?.status ?? "";
    return st === "approved" || st === "rejected";
  }).length;
  const prevShort = queueIndex > 0 ? queueItems[queueIndex - 1] : null;
  const nextShort =
    queueIndex >= 0 && queueIndex < queueTotal - 1
      ? queueItems[queueIndex + 1]
      : null;
  const shortNumber = queueIndex >= 0 ? queueIndex + 1 : null;

  const segmentRoles: string[] = (
    (short.narration as { segments?: { role?: string }[] } | null)?.segments ??
    []
  ).map((s) => s.role ?? "");

  // Load versions on mount
  useEffect(() => {
    void api<ShortVersions>(`/shorts/${shortId}/versions`)
      .then(setVersions)
      .catch(() => null);
  }, [shortId]);

  // Review queue: sibling shorts of the same project, in creation order.
  useEffect(() => {
    if (!short.project_id) return;
    void api<QueueItem[]>(
      `/shorts/?project_id=${encodeURIComponent(short.project_id)}`,
    )
      .then((list) =>
        setQueue(
          [...list].sort((a, b) => a.created_at.localeCompare(b.created_at)),
        ),
      )
      .catch(() => null);
  }, [short.project_id]);

  // Load publishability when reviewing
  useEffect(() => {
    if (review) {
      void api<Publishable>(`/shorts/${shortId}/publishable`)
        .then(setPublishable)
        .catch(() => null);
    }
  }, [shortId, review]);

  // ---- YouTube (Phase 8): connection + uploads, always from the backend ----
  const [ytConn, setYtConn] = useState<YouTubeConnection | null>(null);
  const [ytUploads, setYtUploads] = useState<YouTubeUpload[] | null>(null);

  // ---- Unified YouTube metadata (auto-synced to upload) ----
  const [metaInfo, setMetaInfo] = useState<YouTubeMetadata | null>(null);
  const [metaBusy, setMetaBusy] = useState(false);
  const [metaErr, setMetaErr] = useState<string | null>(null);
  const [metaTick, setMetaTick] = useState(0);

  const [ytTitle, setYtTitle] = useState("");
  const [ytDesc, setYtDesc] = useState("");
  const [ytTags, setYtTags] = useState("");
  const [ytPinnedComment, setYtPinnedComment] = useState("");
  const [commentBusy, setCommentBusy] = useState(false);
  const [commentMsg, setCommentMsg] = useState<string | null>(null);
  const [madeForKids, setMadeForKids] = useState<boolean>(false);
  const metaEdited = useRef(false);

  useEffect(() => {
    let cancelled = false;
    let timer = 0;
    const tickFn = () => {
      void api<YouTubeMetadata>(`/shorts/${shortId}/metadata`)
        .then((m) => {
          if (cancelled) return;
          setMetaInfo(m);
          if (!metaEdited.current) {
            const shortReq = (short as unknown as { requirements?: { title?: string; tags?: string[] } }).requirements;
            const metaObj = short.meta as Record<string, unknown> | null;
            const hookText = (metaObj?.script as { hook?: string } | undefined)?.hook || (short.narration as { hook?: string } | null)?.hook;
            const initTitle = m.title || short.meta?.title || shortReq?.title || hookText || "";
            const initDesc = m.description || short.meta?.description || "";
            const initTags = (m.tags && m.tags.length > 0)
              ? m.tags.join(", ")
              : (short.meta?.tags || shortReq?.tags || []).join(", ");
            const initPinned = m.pinned_comment || (metaObj?.pinned_comment as string | undefined) || "";
            if (initTitle) setYtTitle(initTitle);
            if (initDesc) setYtDesc(initDesc);
            if (initTags) setYtTags(initTags);
            if (initPinned) setYtPinnedComment(initPinned);
          }
          if (
            m.state === "queued" &&
            (m.job_state === "pending" ||
              m.job_state === "running" ||
              m.job_state === "retrying" ||
              m.job_state === null)
          ) {
            timer = window.setTimeout(tickFn, 2500);
          }
        })
        .catch(() => {
          if (!metaEdited.current) {
            const shortReq = (short as unknown as { requirements?: { title?: string; tags?: string[] } }).requirements;
            const metaObj = short.meta as Record<string, unknown> | null;
            const hookText = (metaObj?.script as { hook?: string } | undefined)?.hook || (short.narration as { hook?: string } | null)?.hook;
            const initTitle = short.meta?.title || shortReq?.title || hookText || "";
            const initDesc = short.meta?.description || "";
            const initTags = (short.meta?.tags || shortReq?.tags || []).join(", ");
            const initPinned = (metaObj?.pinned_comment as string | undefined) || "";
            if (initTitle) setYtTitle(initTitle);
            if (initDesc) setYtDesc(initDesc);
            if (initTags) setYtTags(initTags);
            if (initPinned) setYtPinnedComment(initPinned);
          }
        });
    };
    tickFn();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [shortId, metaTick, short]);

  async function generateMetadata() {
    setMetaBusy(true);
    setMetaErr(null);
    try {
      metaEdited.current = false;
      await api(`/shorts/${shortId}/metadata/generate`, { method: "POST" });
      setMetaTick((t) => t + 1);
    } catch (e) {
      setMetaErr((e as Error).message);
    } finally {
      setMetaBusy(false);
    }
  }

  const [ytBusy, setYtBusy] = useState(false);
  const [ytMsg, setYtMsg] = useState<string | null>(null);
  const [ytError, setYtError] = useState<string | null>(null);
  const [ytSchedules, setYtSchedules] = useState<YouTubeSchedule[] | null>(
    null,
  );
  const [showSchedule, setShowSchedule] = useState(false);
  const [schedDate, setSchedDate] = useState("");
  const [schedTime, setSchedTime] = useState("");
  const [schedTz, setSchedTz] = useState(
    typeof window === "undefined" ? "UTC" : "",
  );

  const [selectedPrivacy, setSelectedPrivacy] = useState<string>("public");
  const [ytPlaylists, setYtPlaylists] = useState<Array<{ id: string; title: string; item_count: number }> | null>(null);
  const [selectedPlaylistId, setSelectedPlaylistId] = useState<string>("");
  const [playlistBusy, setPlaylistBusy] = useState<string | null>(null);

  const loadYouTube = useCallback(() => {
    void api<YouTubeConnection>("/youtube/status")
      .then(setYtConn)
      .catch(() => setYtConn({ status: "disconnected" }));
    void api<YouTubeUpload[]>(`/shorts/${shortId}/youtube/uploads`)
      .then(setYtUploads)
      .catch(() => null);
    void api<YouTubeSchedule[]>(`/shorts/${shortId}/youtube/schedules`)
      .then(setYtSchedules)
      .catch(() => null);
    void api<Array<{ id: string; title: string; item_count: number }>>("/youtube/playlists")
      .then(setYtPlaylists)
      .catch(() => setYtPlaylists(null));
  }, [shortId]);

  useEffect(() => {
    // Manual publishing only; do not request a channel connection.
  }, [loadYouTube]);

  // Auto-poll YouTube status until upload and thumbnail jobs reach terminal state
  useEffect(() => {
    const hasActiveUpload = (ytUploads ?? []).some(
      (u) =>
        u.status === "pending" ||
        u.status === "uploading" ||
        u.thumbnail_status === "pending" ||
        u.thumbnail_status === "uploading"
    );
    if (!hasActiveUpload && !ytBusy) return;

    const timer = setInterval(() => {
      loadYouTube();
    }, 2000);
    return () => clearInterval(timer);
  }, [ytUploads, ytBusy, loadYouTube]);

  async function addToPlaylist(pid: string, uploadId?: string) {
    setPlaylistBusy(uploadId || 'busy');
    setYtMsg(null);
    setYtError(null);
    try {
      await api(`/shorts/${shortId}/youtube/add-to-playlist`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ playlist_id: pid }),
      });
      setYtMsg("Added to YouTube playlist successfully!");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
    } finally {
      setPlaylistBusy(null);
    }
  }

  async function postCommentNow() {
    if (!ytPinnedComment.trim()) return;
    setCommentBusy(true);
    setCommentMsg(null);
    try {
      await api(`/shorts/${shortId}/youtube/comment`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: ytPinnedComment.trim() }),
      });
      setCommentMsg("Comment posted to YouTube successfully!");
    } catch (e) {
      setCommentMsg(`Error: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setCommentBusy(false);
    }
  }

  async function uploadToYouTube() {
    setYtBusy(true);
    setYtMsg(null);
    setYtError(null);
    try {
      // Auto-persist metadata locally
      void api(`/shorts/${shortId}/metadata`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: ytTitle.trim() || undefined,
          description: ytDesc.trim(),
          tags: ytTags ? ytTags.split(",").map((t) => t.trim()).filter(Boolean) : [],
          pinned_comment: ytPinnedComment.trim() || undefined,
        }),
      }).catch(() => null);

      await api(`/shorts/${shortId}/youtube/upload`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: ytTitle.trim() || undefined,
          description: ytDesc.trim() || "",
          tags: ytTags ? ytTags.split(",").map((t) => t.trim()).filter(Boolean) : [],
          pinned_comment: ytPinnedComment.trim() || undefined,
          privacy_status: selectedPrivacy,
          self_declared_made_for_kids: madeForKids,
          playlist_id: selectedPlaylistId || undefined,
          force: true,
        }),
      });
      setYtMsg("Upload requested — publishing video and thumbnail...");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
      loadYouTube();
    } finally {
      setYtBusy(false);
    }
  }

  const activeSchedule = (ytSchedules ?? []).find((x) =>
    ACTIVE_SCHEDULE_STATES.includes(x.state),
  );
  const publishedSchedule = (ytSchedules ?? []).find(
    (x) => x.state === "published",
  );
  const uploadedOk = (ytUploads ?? []).some((u) => u.status === "uploaded");
  const ytPanelState = publishedSchedule
    ? "Published"
    : activeSchedule?.state === "paused"
      ? "Paused"
      : activeSchedule
        ? "Scheduled"
        : uploadedOk
          ? "Uploaded"
          : (ytSchedules ?? []).some((x) => x.state === "failed")
            ? "Failed"
            : "Not uploaded";

  // Schedule dialog preview (server recomputes authoritatively).
  useEffect(() => {
    if (!schedTz && typeof window !== "undefined") {
      setSchedTz(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
    }
  }, [schedTz]);
  const schedUtcPreview =
    schedDate && schedTime
      ? zonedWallTimeToUtc(schedDate, schedTime, schedTz || "UTC")
      : null;

  async function submitSchedule() {
    if (!schedDate || !schedTime || !schedUtcPreview) return;
    setYtBusy(true);
    setYtMsg(null);
    setYtError(null);
    try {
      const body: Record<string, unknown> = {
        date: schedDate,
        time: schedTime,
        timezone: schedTz || "UTC",
        title: ytTitle.trim() || undefined,
        description: ytDesc.trim() || undefined,
        tags: ytTags ? ytTags.split(",").map((t) => t.trim()).filter(Boolean) : undefined,
        pinned_comment: ytPinnedComment.trim() || undefined,
        privacy_status: selectedPrivacy,
        self_declared_made_for_kids: madeForKids,
      };
      const res = await api<{
        schedule: YouTubeSchedule;
        created: boolean;
      }>(`/shorts/${shortId}/youtube/schedule`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setYtMsg(
        res.created
          ? `Scheduled for ${res.schedule.scheduled_at_utc} (UTC).`
          : "Identical schedule already exists — no duplicate created.",
      );
      setShowSchedule(false);
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
      loadYouTube();
    } finally {
      setYtBusy(false);
    }
  }

  async function cancelSchedule(scheduleId: string) {
    setYtBusy(true);
    setYtMsg(null);
    setYtError(null);
    try {
      await api(`/youtube/schedules/${scheduleId}/cancel`, {
        method: "POST",
      });
      setYtMsg("Schedule cancelled (local record preserved).");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
      loadYouTube();
    } finally {
      setYtBusy(false);
    }
  }

  async function pauseSchedule(scheduleId: string) {
    setYtBusy(true);
    setYtMsg(null);
    setYtError(null);
    try {
      await api(`/youtube/schedules/${scheduleId}/pause`, {
        method: "POST",
      });
      setYtMsg("Schedule paused (will not upload while paused).");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
      loadYouTube();
    } finally {
      setYtBusy(false);
    }
  }

  async function resumeSchedule(scheduleId: string) {
    setYtBusy(true);
    setYtMsg(null);
    setYtError(null);
    try {
      await api(`/youtube/schedules/${scheduleId}/resume`, {
        method: "POST",
      });
      setYtMsg("Schedule resumed.");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
      loadYouTube();
    } finally {
      setYtBusy(false);
    }
  }

  async function retryThumbnail(uploadId: string) {
    setYtBusy(true);
    try {
      await api(`/youtube/uploads/${uploadId}/retry-thumbnail`, {
        method: "POST",
      });
      setYtMsg("Thumbnail retry requested.");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
    } finally {
      setYtBusy(false);
    }
  }

  async function syncYouTubeStatus() {
    setYtBusy(true);
    setYtMsg(null);
    try {
      await api(`/shorts/${shortId}/youtube/sync`, { method: "POST" });
      setYtMsg("YouTube status synchronized with channel.");
      loadYouTube();
    } catch (e) {
      setYtError(e instanceof Error ? e.message : String(e));
    } finally {
      setYtBusy(false);
    }
  }

  // Init form from review
  useEffect(() => {
    if (review) {
      setFormNotes(review.notes);
      setFormNoteItems(review.note_items ?? []);
      setFormRating(review.rating);
      setChecklist(review.checklist);
      setRejectReason(review.reason);
      setRequestChangesText(review.requested_changes);
    }
  }, [review]);

  // Init script segments from narration
  useEffect(() => {
    const segs = (short.narration as { segments?: { text: string }[] } | null)
      ?.segments;
    if (segs) setScriptSegments(segs.map((s) => s.text));
  }, [short.narration]);

  const msg = (text: string) => {
    setActionMsg(text);
    setTimeout(() => setActionMsg(null), 4000);
  };

  const err = (text: string) => {
    setActionError(text);
    setTimeout(() => setActionError(null), 6000);
  };

  const doAction = useCallback(
    async <T,>(fn: () => Promise<T>, okMsg: string) => {
      setBusy(true);
      setActionError(null);
      try {
        await fn();
        msg(okMsg);
        const updated = await api<Short>(`/shorts/${shortId}`);
        setShort(updated);
        // Best-effort: versioning and the publishability gate can both change
        // as a result of an action (a new version supersedes approval).
        void api<ShortVersions>(`/shorts/${shortId}/versions`)
          .then(setVersions)
          .catch(() => null);
        void api<Publishable>(`/shorts/${shortId}/publishable`)
          .then(setPublishable)
          .catch(() => null);
        // Keep the review queue counters in sync after each action.
        void api<QueueItem[]>(
          `/shorts/?project_id=${encodeURIComponent(updated.project_id)}`,
        )
          .then((list) =>
            setQueue(
              [...list].sort((a, b) =>
                a.created_at.localeCompare(b.created_at),
              ),
            ),
          )
          .catch(() => null);
      } catch (e) {
        err(String(e));
      } finally {
        setBusy(false);
      }
    },
    [shortId],
  );

  const startReview = () =>
    doAction(
      () => patch(`/shorts/${shortId}/review/start`, { reviewer: "local-reviewer" }),
      "Review started.",
    );

  const approve = () =>
    doAction(
      () =>
        patch(`/shorts/${shortId}/review/approve`, {
          checklist,
          reviewer: "local-reviewer",
          notes: formNotes,
          note_items: formNoteItems,
          rating: formRating,
        }),
      "Short approved.",
    );

  const doReject = () => {
    if (!rejectReason.trim()) {
      err("Rejection requires a reason.");
      return;
    }
    doAction(
      () =>
        patch(`/shorts/${shortId}/review/reject`, {
          reason: rejectReason,
          reviewer: "local-reviewer",
          notes: formNotes,
          note_items: formNoteItems,
          rating: formRating,
        }),
      "Short rejected.",
    );
  };

  const doRequestChanges = () => {
    if (!requestChangesText.trim()) {
      err("Requesting changes requires a description.");
      return;
    }
    doAction(
      () =>
        patch(`/shorts/${shortId}/review/request-changes`, {
          requested_changes: requestChangesText,
          reviewer: "local-reviewer",
          notes: formNotes,
          note_items: formNoteItems,
        }),
      "Changes requested.",
    );
  };

  const updateNotes = () =>
    doAction(
      () =>
        patch(`/shorts/${shortId}/review/notes`, {
          notes: formNotes,
          note_items: formNoteItems,
        }),
      "Notes saved.",
    );

  const regenerate = () =>
    doAction(
      () =>
        patch(`/shorts/${shortId}/regenerate`, {
          requested_changes: requestChangesText,
        }),
      "New version started.",
    );

  const doEditScript = () => {
    setEditError(null);
    doAction(
      () =>
        patch<{ short: Short }>(`/shorts/${shortId}/edit-script`, {
          segments: scriptSegments,
        }),
      "Script updated, new version started.",
    );
  };

  // Re-render = a new version with no script change. Fingerprint-keyed
  // artifacts make that honest: unchanged inputs reuse existing media rather
  // than silently rebuilding anything, and history is never overwritten.
  const rerender = () =>
    doAction(
      () => patch(`/shorts/${shortId}/regenerate`, { requested_changes: "" }),
      "Re-render started as a new version.",
    );

  const regenCaptions = () =>
    doAction(
      () => api(`/shorts/${shortId}/captions`, { method: "POST" }),
      "Caption job queued.",
    );

  const regenThumbnail = () =>
    doAction(
      () => api(`/shorts/${shortId}/thumbnail`, { method: "POST" }),
      "Thumbnail job queued.",
    );

  // Per-job retry: re-enters the pipeline at the first incomplete stage
  // (fingerprint-keyed artifacts are reused). Only valid while failed.
  const retryShort = () =>
    doAction(
      () => api(`/shorts/${shortId}/retry`, { method: "POST" }),
      "Retry queued — generation restarts from the first incomplete stage.",
    );

  const origin = (short.narration as { origin?: string } | null)?.origin;
  const validation = short.meta?.validation;
  const captions = short.meta?.captions;
  const thumbnail = short.meta?.thumbnail;
  const dirPlan = short.meta?.director_plan;
  const dirFp = short.meta?.director_fingerprint?.slice(0, 8);

  const canReview =
    short.status === "completed" && review?.status !== "approved";
  const isApproved = review?.status === "approved";
  const isRejected = review?.status === "rejected";
  const isReviewing = review?.status === "reviewing" || review?.status === "needs_changes";
  const isPublishable = publishable?.publishable ?? false;

  return (
    <div style={{ padding: 0, maxWidth: 'none' }}>
      {/* Header */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          marginBottom: 20,
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div>
          <h2 style={{ margin: "0 0 4px" }}>
            {shortNumber !== null
              ? `Short #${String(shortNumber).padStart(2, "0")}`
              : `Short ${short.id.slice(0, 8)}…`}
          </h2>
          <p style={{ margin: 0, color: 'var(--text-2)', fontSize: 13 }}>
            {short.status} · created {new Date(short.created_at).toLocaleString()}
            {queueTotal > 1 ? ` · ${queueReviewed} of ${queueTotal} reviewed` : ""}
          </p>
        </div>
        <div style={{ textAlign: "right" }}>
          <StatusBadge review={review} />
          {queueTotal > 1 && (
            <div className="btn-row" style={{ marginTop: 8, justifyContent: "flex-end" }}>
              {prevShort ? (
                <Link className="btn sm secondary" href={`/shorts/${prevShort.id}`} title="Previous short in this project">
                  ← Prev
                </Link>
              ) : (
                <button className="sm secondary" disabled title="First short in this project">
                  ← Prev
                </button>
              )}
              <span className="muted" style={{ fontSize: 12, alignSelf: "center" }}>
                {queueIndex + 1} / {queueTotal}
              </span>
              {nextShort ? (
                <Link className="btn sm secondary" href={`/shorts/${nextShort.id}`} title="Next short in this project">
                  Next →
                </Link>
              ) : (
                <button className="sm secondary" disabled title="Last short in this project">
                  Next →
                </button>
              )}
            </div>
          )}
          {isApproved && (
            <div style={{ marginTop: 6, color: 'var(--ok)', fontWeight: "bold" }}>
              ✓ READY TO PUBLISH
            </div>
          )}
          {isPublishable && !isApproved && (
            <div style={{ marginTop: 6, color: 'var(--text-3)', fontSize: 13 }}>
              (publishable but not yet approved)
            </div>
          )}
          {!isApproved && !isRejected && !canReview && short.status === "completed" && (
            <div style={{ marginTop: 6, color: 'var(--text-3)', fontSize: 13 }}>
              Not approved
            </div>
          )}
        </div>
      </div>

      <div className="detail-cols">
      <div className="detail-media">
      {/* Video preview */}
      {short.output_path ? (
        <div style={{ marginBottom: 20 }}>
          <video
            key={short.id}
            controls
            src={`${API}/shorts/${shortId}/media/video`}
            style={{
              width: "100%",
              background: "var(--bg)",
              borderRadius: "var(--radius-lg)",
              border: "1px solid var(--border)",
            }}
          />
          <div style={{ marginTop: 8, display: "flex", gap: 8 }}>
            <a
              className="btn"
              href={`${API}/shorts/${shortId}/media/video`}
              target="_blank"
              rel="noreferrer"
            >
              Open Video
            </a>
            <a
              className="btn secondary sm"
              href={`${API}/shorts/${shortId}/media/video?download=1`}
            >
              Download MP4
            </a>
            {thumbnail ? (
              <a
                className="btn secondary sm"
                href={`${API}/shorts/${shortId}/media/thumbnail?download=1`}
              >
                Download Thumbnail
              </a>
            ) : null}
          </div>
          {thumbnail ? (
            <img
              src={`${API}/shorts/${shortId}/media/thumbnail`}
              alt="Thumbnail"
              style={{
                display: "block",
                marginTop: 8,
                maxWidth: 240,
                border: '1px solid var(--border)',
              }}
            />
          ) : null}
        </div>
      ) : (
        <p style={{ color: 'var(--text-3)' }}>No output yet.</p>
      )}
      </div>
      <div className="detail-body">

      {/* Tabs */}
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        {(["review", "script", "versions"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            style={{
              fontWeight: tab === t ? "bold" : "normal",
              borderBottom:
                tab === t ? "2px solid var(--accent)" : "2px solid transparent",
              background: 'transparent',
              border: "none",
              cursor: "pointer",
              fontSize: 14,
              padding: "4px 8px",
            }}
          >
            {t === "review"
              ? "Review"
              : t === "script"
                ? "Script"
                : `Versions${versions ? ` (${versions.length})` : ""}`}
          </button>
        ))}
      </div>

      {/* ---- Review tab ---- */}
      {tab === "review" && (
        <div>
          {/* AI Director edit plan — visible editorial decisions */}
          {dirPlan && (
            <Details title={`Edit Plan${dirFp ? ` · ${dirFp}` : ""} · ${dirPlan.shots.length} shots · ${dirPlan.planned_duration_s.toFixed(1)}s`}>
              <div style={{ display: "grid", gap: 10, fontSize: 13 }}>
                {dirPlan.hook && (
                  <div>
                    <div style={{ color: "var(--text-2)", marginBottom: 2 }}>HOOK</div>
                    <div style={{ fontWeight: 500, fontStyle: "italic", color: "var(--text-1)" }}>
                      "{dirPlan.hook}"
                    </div>
                  </div>
                )}
                {dirPlan.story_arc && (
                  <div>
                    <div style={{ color: "var(--text-2)", marginBottom: 2 }}>STORY ARC</div>
                    <div>{dirPlan.story_arc}</div>
                  </div>
                )}
                {dirPlan.payoff && (
                  <div>
                    <div style={{ color: "var(--text-2)", marginBottom: 2 }}>PAYOFF</div>
                    <div>{dirPlan.payoff}</div>
                  </div>
                )}
                <div>
                  <div style={{ color: "var(--text-2)", marginBottom: 4 }}>
                    SHOTS ({dirPlan.shots.length})
                  </div>
                  {dirPlan.shots.map((s, i) => (
                    <div
                      key={s.shot_id}
                      style={{
                        display: "flex",
                        gap: 8,
                        alignItems: "baseline",
                        padding: "3px 0",
                        borderTop: i > 0 ? "1px solid var(--border)" : undefined,
                      }}
                    >
                      <span style={{ color: "var(--text-3)", minWidth: 22 }}>{i + 1}.</span>
                      <span style={{
                        minWidth: 64,
                        fontSize: 11,
                        textTransform: "uppercase",
                        letterSpacing: "0.04em",
                        color: "var(--accent, #4f8ef7)",
                      }}>{s.purpose}</span>
                      <span style={{ color: "var(--text-2)", minWidth: 90, fontFamily: "monospace", fontSize: 12 }}>
                        {s.source_start_s.toFixed(1)}–{s.source_end_s.toFixed(1)}s
                      </span>
                      <span style={{ flex: 1, color: "var(--text-3)", fontSize: 12 }}>
                        {s.crop_strategy}
                        {s.punch_in_scale > 1 ? ` · ${s.punch_in_scale.toFixed(1)}×` : ""}
                        {s.transition_out ? ` · ${s.transition_out}→` : ""}
                      </span>
                      {s.rationale && (
                        <span style={{ color: "var(--text-4)", fontSize: 11, fontStyle: "italic" }}>
                          {s.rationale}
                        </span>
                      )}
                    </div>
                  ))}
                </div>
                {dirPlan.ending && (
                  <div>
                    <div style={{ color: "var(--text-2)", marginBottom: 2 }}>ENDING</div>
                    <div>{dirPlan.ending}</div>
                  </div>
                )}
                <div style={{ color: "var(--text-4)", fontSize: 11, borderTop: "1px solid var(--border)", paddingTop: 6 }}>
                  {dirPlan.provider !== "none"
                    ? `${dirPlan.provider} / ${dirPlan.model} · ${dirPlan.prompt_id} v${dirPlan.prompt_version}`
                    : "AI Director disabled — single-shot fallback"}
                </div>
              </div>
            </Details>
          )}

          {/* Technical metadata */}
          {short.meta?.music_status && <p>{short.meta.music_status}</p>}
          {short.meta?.music_credit?.attribution && (
            <Details title="Music attribution">
              <p>Include this credit in your video description:</p>
              <pre style={{ whiteSpace: "pre-wrap" }}>{short.meta.music_credit.attribution}</pre>
            </Details>
          )}
          <Details title="Technical details">
          <table style={{ fontSize: 13, width: "100%" }}>
            <tbody>
              {[
                ["Pipeline status", short.status],
                ["Narration origin", origin ?? "—"],
                [
                  "Validation",
                  validation
                    ? `${(validation as { dimensions?: string }).dimensions ?? ""} · ${
                        (validation as { duration_s?: number }).duration_s?.toFixed(1) ?? ""
                      }s`
                    : "—",
                ],
                [
                  "Captions",
                  captions
                    ? `ON · ${(captions as { source?: string }).source ?? "?"} · ${
                        (captions as { caption_count?: number }).caption_count ?? 0
                      } caps`
                    : "OFF",
                ],
                [
                  "Thumbnail",
                  thumbnail
                    ? `${(thumbnail as { width?: number }).width ?? 0}×${
                        (thumbnail as { height?: number }).height ?? 0
                      } · ${(thumbnail as { strategy?: string }).strategy ?? ""}`
                    : "—",
                ],
                [
                  "Fingerprints",
                  [
                    short.narration_fingerprint?.slice(0, 8),
                    short.render_fingerprint?.slice(0, 8),
                  ]
                    .filter(Boolean)
                    .join(" · ") || "—",
                ],
              ].map(([label, value]) => (
                <tr key={label as string}>
                  <td style={{ color: 'var(--text-2)', paddingRight: 12, whiteSpace: "nowrap" }}>
                    {label}
                  </td>
                  <td>{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </Details>

          {/* Publishability */}
          {publishable && !publishable.publishable && (
            <div
              style={{
                background: 'var(--warn-dim)',
                border: '1px solid var(--warn)',
                borderRadius: 4,
                padding: "8px 12px",
                marginBottom: 16,
                fontSize: 13,
              }}
            >
              <strong>Not publishable:</strong>
              <ul style={{ margin: "4px 0 0 20px" }}>
                {publishable.reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Checklist */}
          {short.status === "completed" && (
            <div style={{ marginBottom: 16 }}>
              <h3 style={{ fontSize: 14, marginBottom: 8 }}>Quality checklist</h3>
              <ChecklistEditor
                checklist={checklist}
                disabled={isApproved || isRejected}
                onChange={setChecklist}
              />
            </div>
          )}

          {/* Review notes */}
          {short.status === "completed" && (
            <div style={{ marginBottom: 16 }}>
              <h3 style={{ fontSize: 14, marginBottom: 8 }}>Notes</h3>
              <textarea
                value={formNotes}
                onChange={(e) => setFormNotes(e.target.value)}
                placeholder="Free-form notes…"
                disabled={isApproved || isRejected}
                rows={3}
                style={{ width: "100%", fontSize: 13, resize: "vertical" }}
              />
              <div style={{ marginTop: 6 }}>
                <span style={{ fontSize: 13, marginRight: 8 }}>Structured notes:</span>
                <NoteItemsEditor
                  items={formNoteItems}
                  onChange={setFormNoteItems}
                />
              </div>
              <div style={{ marginTop: 8 }}>
                <label style={{ fontSize: 13 }}>
                  Rating:{" "}
                  <select
                    value={formRating ?? ""}
                    disabled={isApproved || isRejected}
                    onChange={(e) =>
                      setFormRating(
                        e.target.value ? Number(e.target.value) : null,
                      )
                    }
                  >
                    <option value="">—</option>
                    {[1, 2, 3, 4, 5].map((r) => (
                      <option key={r} value={r}>
                        {r}★
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </div>
          )}

          {/* Rejection reason */}
          {isReviewing && (
            <div style={{ marginBottom: 16 }}>
              <h3 style={{ fontSize: 14, marginBottom: 8 }}>Rejection reason</h3>
              <textarea
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                placeholder="Required when rejecting…"
                rows={2}
                style={{ width: "100%", fontSize: 13, resize: "vertical" }}
              />
            </div>
          )}

          {/* Request changes */}
          {(review?.status === "reviewing" || review?.status === "needs_changes") && (
            <div style={{ marginBottom: 16 }}>
              <h3 style={{ fontSize: 14, marginBottom: 8 }}>
                Request changes
              </h3>
              <textarea
                value={requestChangesText}
                onChange={(e) => setRequestChangesText(e.target.value)}
                placeholder="Describe what needs to change…"
                rows={2}
                style={{ width: "100%", fontSize: 13, resize: "vertical" }}
              />
            </div>
          )}

          {/* Action buttons */}
          {short.status === "failed" && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 16 }}>
              <button
                onClick={retryShort}
                disabled={busy}
                className="btn primary"
                title="Re-enter the pipeline at the first incomplete stage"
              >
                {busy ? "Queuing…" : "Retry Generation"}
              </button>
            </div>
          )}
          {short.status === "completed" && (
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginBottom: 20 }}>
              {!review && (
                <button onClick={startReview} disabled={busy} className="btn primary">
                  Start Review
                </button>
              )}
              {isReviewing && !isApproved && (
                <>
                  <button onClick={approve} disabled={busy} className="btn primary">
                    ✓ Approve Short
                  </button>
                  <button onClick={doReject} disabled={busy} className="btn danger">
                    ✕ Reject
                  </button>
                  <button className="btn secondary" onClick={doRequestChanges} disabled={busy}>
                    Needs Changes
                  </button>
                </>
              )}
              {short.status === "completed" && (
                <button className="btn secondary sm" onClick={updateNotes} disabled={busy}>
                  Save Notes
                </button>
              )}
              <button
                onClick={regenerate}
                disabled={busy}
                className="btn secondary sm"
                title="Regenerate this short with fresh narration, audio, and thumbnail assets"
              >
                🔄 Regenerate Short
              </button>
            </div>
          )}

          {/* Feedback */}
          {actionMsg && (
            <p style={{ color: 'var(--ok)', fontSize: 13, marginTop: 8 }}>
              {actionMsg}
            </p>
          )}
          {actionError && (
            <p style={{ color: 'var(--err)', fontSize: 13, marginTop: 8 }}>
              {actionError}
            </p>
          )}

          {/* ---- Step 2: YouTube Metadata (Unified & Auto-Synced) ---- */}
          {short.status === "completed" && (
            <div
              style={{
                marginTop: 20,
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: 16,
                backgroundColor: "var(--card-bg, rgba(255,255,255,0.01))",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 8,
                  flexWrap: "wrap",
                  marginBottom: 12,
                }}
              >
                <div>
                  <h3 style={{ fontSize: 15, margin: 0, fontWeight: 600 }}>
                    Step 2: Video Title &amp; Description
                  </h3>
                  <div style={{ fontSize: 12, color: "var(--text-3)", marginTop: 2 }}>
                    Auto-synced to YouTube publishing — edit anytime.
                  </div>
                </div>
                <button
                  onClick={() => void generateMetadata()}
                  disabled={metaBusy || metaInfo?.state === "queued"}
                  className="btn secondary sm"
                  style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                  title="Generate title, description, and tags with AI"
                >
                  {metaBusy || metaInfo?.state === "queued" ? "✨ Generating AI Draft…" : "✨ Generate with AI"}
                </button>
              </div>

              {metaErr && (
                <div style={{ color: "var(--err)", fontSize: 12, marginBottom: 8 }}>
                  {metaErr}
                </div>
              )}

              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                    <label style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)" }}>
                      Title
                    </label>
                    <span style={{ fontSize: 11, color: ytTitle.length > 90 ? "var(--warn)" : "var(--text-3)" }}>
                      {ytTitle.length}/100
                    </span>
                  </div>
                  <input
                    value={ytTitle}
                    onChange={(e) => {
                      metaEdited.current = true;
                      setYtTitle(e.target.value);
                    }}
                    placeholder="Short Title (up to 100 characters)"
                    maxLength={100}
                    style={{ fontSize: 13, width: "100%" }}
                  />
                </div>

                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                    <label style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)" }}>
                      Description
                    </label>
                    <span style={{ fontSize: 11, color: ytDesc.length > 4500 ? "var(--warn)" : "var(--text-3)" }}>
                      {ytDesc.length}/5000
                    </span>
                  </div>
                  <textarea
                    value={ytDesc}
                    onChange={(e) => {
                      metaEdited.current = true;
                      setYtDesc(e.target.value);
                    }}
                    placeholder="Short description and hashtags..."
                    rows={4}
                    maxLength={5000}
                    style={{ fontSize: 13, width: "100%", resize: "vertical", fontFamily: "inherit" }}
                  />
                </div>

                <div>
                  <label style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)", display: "block", marginBottom: 4 }}>
                    Tags (comma-separated)
                  </label>
                  <input
                    value={ytTags}
                    onChange={(e) => {
                      metaEdited.current = true;
                      setYtTags(e.target.value);
                    }}
                    placeholder="shorts, gaming, facts, viral"
                    style={{ fontSize: 13, width: "100%" }}
                  />
                  {ytTags && (
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
                      {ytTags.split(",").map((t, idx) => t.trim() && (
                        <span key={idx} style={{ fontSize: 11, padding: "2px 8px", borderRadius: 12, backgroundColor: "var(--bg-2)", border: "1px solid var(--border)", color: "var(--text-2)" }}>
                          #{t.trim()}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                    <label style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)" }}>
                      Pinned Comment (Debate Prompt)
                    </label>
                    <span style={{ fontSize: 11, color: "var(--text-3)" }}>
                      Auto-posted to discussion thread on publish
                    </span>
                  </div>
                  <textarea
                    value={ytPinnedComment}
                    onChange={(e) => {
                      metaEdited.current = true;
                      setYtPinnedComment(e.target.value);
                    }}
                    placeholder="e.g. Which fact surprised you most? Drop your thoughts below 👇"
                    rows={2}
                    maxLength={1000}
                    style={{ fontSize: 13, width: "100%", resize: "vertical", fontFamily: "inherit" }}
                  />
                  {uploadedOk && (
                    <div style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 8 }}>
                      <button
                        type="button"
                        onClick={() => void postCommentNow()}
                        disabled={commentBusy || !ytPinnedComment.trim()}
                        className="btn secondary sm"
                        style={{ fontSize: 12, padding: "4px 10px" }}
                      >
                        {commentBusy ? "Posting…" : "💬 Post Comment to YouTube"}
                      </button>
                      {commentMsg && (
                        <span style={{ fontSize: 12, color: commentMsg.startsWith("Error") ? "var(--err)" : "var(--ok, #22c55e)" }}>
                          {commentMsg}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* ---- Step 3: Publish to YouTube ---- */}
          {ytConn?.status === "connected" && short.status === "completed" && (
            <div
              style={{
                marginTop: 20,
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: 16,
                backgroundColor: "var(--card-bg, rgba(255,255,255,0.01))",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                <h3 style={{ fontSize: 15, margin: 0, fontWeight: 600 }}>
                  Step 3: Publish to YouTube
                </h3>
                {ytConn?.status === "connected" && (
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <button
                      type="button"
                      onClick={syncYouTubeStatus}
                      disabled={ytBusy}
                      style={{
                        fontSize: 12,
                        padding: "3px 8px",
                        background: "transparent",
                        border: "1px solid var(--border)",
                        borderRadius: 4,
                        color: "var(--text-2)",
                        cursor: ytBusy ? "not-allowed" : "pointer",
                      }}
                      title="Sync live status from YouTube channel"
                    >
                      {ytBusy ? "Syncing…" : "🔄 Sync YouTube"}
                    </button>
                    <span style={{ fontSize: 12, padding: "3px 10px", borderRadius: 12, backgroundColor: "rgba(34, 197, 94, 0.15)", color: "#22c55e", fontWeight: 500, display: "inline-flex", alignItems: "center", gap: 5 }}>
                      <span style={{ width: 6, height: 6, borderRadius: "50%", backgroundColor: "#22c55e" }} />
                      {ytConn.channel_title ? `Channel: ${ytConn.channel_title}` : "Connected"}
                    </span>
                  </div>
                )}
              </div>

              {!ytConn && <p style={{ color: 'var(--text-3)', fontSize: 13 }}>Checking connection…</p>}
              {ytConn?.status !== "connected" && (
                <div style={{ padding: "10px 14px", border: "1px solid var(--border)", borderRadius: 6, backgroundColor: "rgba(255,255,255,0.02)", fontSize: 13 }}>
                  YouTube channel is not connected.{" "}
                  <a href="/settings#youtube" style={{ color: "var(--accent)", fontWeight: 500 }}>
                    Connect YouTube Channel in Settings →
                  </a>
                </div>
              )}

              {ytConn?.status === "connected" && !isPublishable && (
                <div style={{ padding: "10px 14px", border: "1px solid var(--warn)", borderRadius: 6, backgroundColor: "var(--warn-dim)", fontSize: 13, color: "var(--warn)" }}>
                  Upload disabled — this Short is not marked publishable yet. Check review status above.
                </div>
              )}

              {ytConn?.status === "connected" && isPublishable && (
                <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  {/* Thumbnail Preview Banner */}
                  <div style={{ display: "flex", gap: 14, alignItems: "center", padding: "10px 14px", border: "1px solid var(--border)", borderRadius: 6, backgroundColor: "rgba(255,255,255,0.02)" }}>
                    {short.meta?.thumbnail ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={`${API}/shorts/${shortId}/media/thumbnail`}
                        alt="Thumbnail"
                        style={{ width: 64, height: 96, objectFit: "cover", borderRadius: 4, border: "1px solid var(--border)" }}
                      />
                    ) : (
                      <div style={{ width: 64, height: 96, display: "flex", alignItems: "center", justifyContent: "center", backgroundColor: "var(--bg-2)", borderRadius: 4, fontSize: 10, color: "var(--text-3)", textAlign: "center", border: "1px solid var(--border)", padding: 4 }}>
                        No thumb
                      </div>
                    )}
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 13, fontWeight: 600 }}>Custom Cover Thumbnail</div>
                      <div style={{ fontSize: 12, color: "var(--text-3)", marginTop: 2 }}>
                        {short.meta?.thumbnail
                          ? "9:16 vertical cover frame is ready and will be automatically set on YouTube."
                          : "Custom cover frame ready for upload."}
                      </div>
                    </div>
                  </div>

                  {/* Target Settings */}
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 12 }}>
                    <div>
                      <label htmlFor="detail-yt-privacy" style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)", display: "block", marginBottom: 4 }}>
                        Visibility
                      </label>
                      <select
                        id="detail-yt-privacy"
                        value={selectedPrivacy}
                        onChange={(e) => setSelectedPrivacy(e.target.value)}
                        style={{ fontSize: 13, width: "100%" }}
                      >
                        <option value="public">Public (Everyone can watch)</option>
                        <option value="unlisted">Unlisted (Anyone with link)</option>
                        <option value="private">Private (Only you)</option>
                      </select>
                    </div>

                    {ytPlaylists && ytPlaylists.length > 0 && (
                      <div>
                        <label htmlFor="detail-yt-playlist" style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)", display: "block", marginBottom: 4 }}>
                          Target Playlist
                        </label>
                        <select
                          id="detail-yt-playlist"
                          value={selectedPlaylistId}
                          onChange={(e) => setSelectedPlaylistId(e.target.value)}
                          style={{ fontSize: 13, width: "100%" }}
                        >
                          <option value="">None (Upload only)</option>
                          {ytPlaylists.map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.title} ({p.item_count} items)
                            </option>
                          ))}
                        </select>
                      </div>
                    )}

                    <div>
                      <label htmlFor="detail-yt-kids" style={{ fontSize: 12, fontWeight: 600, color: "var(--text-2)", display: "block", marginBottom: 4 }}>
                        Made for Kids
                      </label>
                      <select
                        id="detail-yt-kids"
                        value={madeForKids ? "true" : "false"}
                        onChange={(e) => setMadeForKids(e.target.value === "true")}
                        style={{ fontSize: 13, width: "100%" }}
                      >
                        <option value="false">No (Not made for kids)</option>
                        <option value="true">Yes (Made for kids)</option>
                      </select>
                    </div>
                  </div>

                  {/* Primary Upload Actions */}
                  <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", marginTop: 4 }}>
                    <button
                      onClick={uploadToYouTube}
                      disabled={busy || ytBusy}
                      className="btn primary"
                      style={{ fontSize: 14, padding: "8px 18px", display: "inline-flex", alignItems: "center", gap: 6 }}
                    >
                      {ytBusy ? "🚀 Uploading…" : "🚀 Upload to YouTube"}
                    </button>
                    {!activeSchedule && (
                      <button
                        onClick={() => setShowSchedule(!showSchedule)}
                        disabled={busy || ytBusy}
                        className="btn secondary"
                        style={{ fontSize: 13 }}
                      >
                        📅 Schedule Upload
                      </button>
                    )}
                  </div>

                  {/* Published Success Banner */}
                  {ytUploads && ytUploads.find((u) => u.status === "uploaded" && u.youtube_video_id) && (
                    <div style={{ padding: "14px 16px", backgroundColor: "rgba(34, 197, 94, 0.08)", border: "1px solid rgba(34, 197, 94, 0.3)", borderRadius: 8, display: "flex", flexDirection: "column", gap: 8 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, color: "#22c55e", fontWeight: 600, fontSize: 14 }}>
                          <span>✓</span> Published on YouTube
                        </div>
                        <span style={{ fontSize: 11, padding: "2px 8px", borderRadius: 4, backgroundColor: "rgba(34, 197, 94, 0.15)", color: "#22c55e", textTransform: "uppercase", fontWeight: 600 }}>
                          {ytUploads.find((u) => u.status === "uploaded")?.privacy_status || "public"}
                        </span>
                      </div>
                      <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", marginTop: 4 }}>
                        <a
                          href={`https://youtube.com/shorts/${ytUploads.find((u) => u.status === "uploaded")?.youtube_video_id}`}
                          target="_blank"
                          rel="noreferrer"
                          style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "7px 16px", backgroundColor: "#ff0000", color: "#fff", borderRadius: 6, fontSize: 13, fontWeight: 600, textDecoration: "none" }}
                        >
                          ▶ Watch on YouTube Shorts
                        </a>
                        <a
                          href={`https://studio.youtube.com/video/${ytUploads.find((u) => u.status === "uploaded")?.youtube_video_id}/edit`}
                          target="_blank"
                          rel="noreferrer"
                          style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "7px 14px", border: "1px solid var(--border)", borderRadius: 6, fontSize: 13, color: "var(--text-1)", textDecoration: "none" }}
                        >
                          Open in YouTube Studio
                        </a>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {ytConn?.status === "connected" && activeSchedule && (
                <div style={{ marginTop: 12, display: "flex", gap: 8, alignItems: "center" }}>
                  {(activeSchedule.state === "scheduled" || activeSchedule.state === "retry_wait") && (
                    <button
                      onClick={() => pauseSchedule(activeSchedule.id)}
                      disabled={ytBusy}
                      className="secondary"
                      title="Pause upload schedule"
                    >
                      ⏸️ Pause Schedule
                    </button>
                  )}
                  {activeSchedule.state === "paused" && (
                    <button
                      onClick={() => resumeSchedule(activeSchedule.id)}
                      disabled={ytBusy}
                      className="primary"
                      title="Resume upload schedule"
                    >
                      ▶️ Resume Schedule
                    </button>
                  )}
                  <button
                    onClick={() => cancelSchedule(activeSchedule.id)}
                    disabled={ytBusy}
                    style={{ color: 'var(--err)' }}
                  >
                    Cancel Schedule
                  </button>
                </div>
              )}

              {/* Schedule Drawer */}
              {showSchedule && (
                <div
                  style={{
                    border: '1px solid var(--border)',
                    borderRadius: 6,
                    padding: 14,
                    marginTop: 12,
                    fontSize: 13,
                    backgroundColor: "var(--bg-2)",
                  }}
                >
                  <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                    <label>
                      Date{" "}
                      <input
                        type="date"
                        value={schedDate}
                        onChange={(e) => setSchedDate(e.target.value)}
                      />
                    </label>
                    <label>
                      Time{" "}
                      <input
                        type="time"
                        value={schedTime}
                        onChange={(e) => setSchedTime(e.target.value)}
                        step={60}
                      />
                    </label>
                    <label>
                      Timezone{" "}
                      <input
                        value={schedTz}
                        onChange={(e) => setSchedTz(e.target.value)}
                        placeholder="IANA zone, e.g. Asia/Kolkata"
                        style={{ width: 200 }}
                      />
                    </label>
                  </div>
                  {schedDate && schedTime && (
                    <p style={{ marginTop: 8 }}>
                      {!schedUtcPreview ? (
                        <span style={{ color: 'var(--err)' }}>
                          Invalid time or timezone — server would reject.
                        </span>
                      ) : (
                        <>
                          Local:{" "}
                          {`${schedDate} ${schedTime} (${schedTz || "UTC"})`}{" · UTC: "}
                          <strong>
                            {schedUtcPreview.toISOString().replace("T", " ").slice(0, 16)}
                          </strong>
                          {" · Shows as in your browser: "}
                          {schedUtcPreview.toLocaleString()}
                        </>
                      )}
                    </p>
                  )}
                  <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                    <button
                      onClick={submitSchedule}
                      disabled={ytBusy || !schedUtcPreview || !schedDate || !schedTime}
                      className="btn primary sm"
                    >
                      Confirm Schedule
                    </button>
                    <button onClick={() => setShowSchedule(false)} disabled={ytBusy} className="btn secondary sm">
                      Discard
                    </button>
                  </div>
                </div>
              )}

              {ytMsg && (
                <p style={{ color: 'var(--ok)', fontSize: 13, marginTop: 10 }}>{ytMsg}</p>
              )}
              {ytError && (
                <p style={{ color: 'var(--err)', fontSize: 13, marginTop: 10 }}>{ytError}</p>
              )}
              {ytUploads && ytUploads.length > 0 && (
                <table style={{ fontSize: 13, width: "100%", marginTop: 8 }}>
                  <thead>
                    <tr>
                      <th align="left">Status</th>
                      <th align="left">Video</th>
                      <th align="left">Thumbnail</th>
                      <th align="left">Playlist</th>
                      <th align="left">Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ytUploads.map((u) => (
                      <tr key={u.id}>
                        <td>
                          {u.status}
                          {u.failure_reason && (
                            <span title={u.failure_reason} style={{ color: 'var(--err)' }}>
                              {" "}⚠ {u.error_kind}
                            </span>
                          )}
                        </td>
                        <td>
                          {u.youtube_video_id ? (
                            <a
                              href={`https://www.youtube.com/watch?v=${u.youtube_video_id}`}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {u.youtube_video_id}
                            </a>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>
                          {u.thumbnail_status ?? "none"}
                          {u.thumbnail_status === "failed" && (
                            <button
                              onClick={() => retryThumbnail(u.id)}
                              disabled={ytBusy}
                              style={{ marginLeft: 6, fontSize: 12 }}
                            >
                              Retry
                            </button>
                          )}
                        </td>
                        <td>
                          {u.status === "uploaded" && u.youtube_video_id ? (
                            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                              <select
                                style={{ fontSize: 12, padding: "2px 6px", maxWidth: 140 }}
                                defaultValue=""
                                disabled={playlistBusy === u.id || !ytPlaylists || ytPlaylists.length === 0}
                                onChange={(e) => {
                                  if (e.target.value) {
                                    void addToPlaylist(e.target.value, u.id);
                                    e.target.value = "";
                                  }
                                }}
                              >
                                <option value="" disabled>Add to playlist…</option>
                                {ytPlaylists?.map((p) => (
                                  <option key={p.id} value={p.id}>{p.title}</option>
                                ))}
                              </select>
                              {playlistBusy === u.id && <span style={{ fontSize: 11 }}>Adding…</span>}
                            </div>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>
                          {u.created_at
                            ? new Date(u.created_at).toLocaleString()
                            : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {ytSchedules && ytSchedules.length > 0 && (
                <table style={{ fontSize: 13, width: "100%", marginTop: 8 }}>
                  <thead>
                    <tr>
                      <th align="left">Schedule</th>
                      <th align="left">State</th>
                      <th align="left">Version</th>
                      <th align="left">Scheduled (UTC)</th>
                      <th align="left">Video</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ytSchedules.map((sc) => (
                      <tr key={sc.id}>
                        <td>
                          {new Date(sc.scheduled_at_utc).toLocaleString()}{" "}
                          <span style={{ color: 'var(--text-3)' }}>({sc.timezone})</span>
                          {sc.failure_reason && (
                            <span
                              title={sc.failure_reason}
                              style={{ color: 'var(--err)' }}
                            >
                              {" "}⚠ {sc.error_kind}
                            </span>
                          )}
                        </td>
                        <td>
                          {sc.state}
                          {sc.state === "published" && sc.published_at
                            ? ` @ ${new Date(sc.published_at).toLocaleString()}`
                            : ""}
                        </td>
                        <td>v{sc.version_number}</td>
                        <td>
                          {sc.scheduled_at_utc.slice(0, 16).replace("T", " ")}
                        </td>
                        <td>
                          {sc.youtube_video_id ? (
                            <a
                              href={`https://www.youtube.com/watch?v=${sc.youtube_video_id}`}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {sc.youtube_video_id}
                            </a>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </div>
      )}

      {/* ---- Script tab ---- */}
      {tab === "script" && (
        <div>
          {scriptSegments.length === 0 ? (
            <p style={{ color: 'var(--text-3)' }}>No narration segments.</p>
          ) : (
            <>
              <p style={{ fontSize: 13, color: 'var(--text-2)', marginBottom: 8 }}>
                Edit segment text. Timings will be recomputed when you save.
              </p>
              {scriptSegments.map((text, i) => (
                <div key={i} style={{ marginBottom: 8 }}>
                  <label
                    style={{ fontSize: 12, color: 'var(--text-2)', display: "block" }}
                  >
                    Segment {i + 1}
                    {segmentRoles[i] ? (
                      <span
                        className={`role-tag ${segmentRoles[i]}`}
                        style={{ marginLeft: 8 }}
                      >
                        {segmentRoles[i].toUpperCase()}
                      </span>
                    ) : null}
                  </label>
                  <textarea
                    value={text}
                    onChange={(e) => {
                      const next = [...scriptSegments];
                      next[i] = e.target.value;
                      setScriptSegments(next);
                    }}
                    rows={2}
                    style={{ width: "100%", fontSize: 13, resize: "vertical" }}
                  />
                </div>
              ))}
              {editError && (
                <p style={{ color: 'var(--err)', fontSize: 13 }}>{editError}</p>
              )}
              <button onClick={doEditScript} disabled={busy}>
                Save Script &amp; Start New Version
              </button>
              {actionMsg && (
                <p style={{ color: 'var(--ok)', fontSize: 13, marginTop: 8 }}>
                  {actionMsg}
                </p>
              )}
              {actionError && (
                <p style={{ color: 'var(--err)', fontSize: 13, marginTop: 8 }}>
                  {actionError}
                </p>
              )}
            </>
          )}
        </div>
      )}

      {/* ---- Versions tab ---- */}
      {tab === "versions" && (
        <div>
          {!versions ? (
            <p style={{ color: 'var(--text-3)' }}>Loading…</p>
          ) : versions.length === 0 ? (
            <p style={{ color: 'var(--text-3)' }}>No versions.</p>
          ) : (
            <table style={{ fontSize: 13, width: "100%" }}>
              <thead>
                <tr>
                  <th align="left">#</th>
                  <th align="left">Short ID</th>
                  <th align="left">Status</th>
                  <th align="left">Review</th>
                  <th align="left">Created</th>
                </tr>
              </thead>
              <tbody>
                {versions.map((v) => {
                  const vReview = v.meta?.review;
                  const vVer = v.meta?.version;
                  return (
                    <tr key={v.id}>
                      <td>
                        {vVer ? `v${vVer.version_number}` : "v1"}
                      </td>
                      <td>
                        {v.id === shortId ? (
                          <b>{v.id.slice(0, 8)}… (this)</b>
                        ) : (
                          <a href={`/shorts/${v.id}`}>{v.id.slice(0, 8)}…</a>
                        )}
                      </td>
                      <td>{v.status}</td>
                      <td>
                        <StatusBadge review={vReview ?? null} />
                      </td>
                      <td>{new Date(v.created_at).toLocaleString()}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}
      </div>
      </div>
    </div>
  );
}
