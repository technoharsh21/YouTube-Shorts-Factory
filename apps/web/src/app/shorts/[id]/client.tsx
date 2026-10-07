"use client";

import { useCallback, useEffect, useState } from "react";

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

const REVIEW_STATUS_COLORS: Record<string, string> = {
  ready_for_review: "#888",
  reviewing: "#f90",
  needs_changes: "#c60",
  approved: "green",
  rejected: "crimson",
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
          <button onClick={() => remove(i)} style={{ color: "crimson" }}>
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
  if (!review) return <span style={{ color: "#888" }}>—</span>;
  const color = REVIEW_STATUS_COLORS[review.status] ?? "#888";
  return (
    <span
      style={{
        color,
        fontWeight: "bold",
        textTransform: "uppercase",
        fontSize: 13,
      }}
    >
      {REVIEW_STATUS_LABELS[review.status] ?? review.status}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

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

  // Load versions on mount
  useEffect(() => {
    void api<ShortVersions>(`/shorts/${shortId}/versions`)
      .then(setVersions)
      .catch(() => null);
  }, [shortId]);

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
  const [ytTitle, setYtTitle] = useState("");
  const [ytBusy, setYtBusy] = useState(false);
  const [ytMsg, setYtMsg] = useState<string | null>(null);
  const [ytError, setYtError] = useState<string | null>(null);

  const loadYouTube = useCallback(() => {
    void api<YouTubeConnection>("/youtube/status")
      .then(setYtConn)
      .catch(() => setYtConn({ status: "disconnected" }));
    void api<YouTubeUpload[]>(`/shorts/${shortId}/youtube/uploads`)
      .then(setYtUploads)
      .catch(() => null);
  }, [shortId]);

  useEffect(() => {
    loadYouTube();
  }, [loadYouTube]);

  async function uploadToYouTube() {
    setYtBusy(true);
    setYtMsg(null);
    setYtError(null);
    try {
      const qs = new URLSearchParams();
      if (ytTitle.trim()) qs.set("title", ytTitle.trim());
      await api(`/shorts/${shortId}/youtube/upload?${qs.toString()}`, {
        method: "POST",
      });
      setYtMsg("Upload requested — the worker will report progress.");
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

  const origin = (short.narration as { origin?: string } | null)?.origin;
  const validation = short.meta?.validation;
  const captions = short.meta?.captions;
  const thumbnail = short.meta?.thumbnail;

  const canReview =
    short.status === "completed" && review?.status !== "approved";
  const isApproved = review?.status === "approved";
  const isRejected = review?.status === "rejected";
  const isReviewing = review?.status === "reviewing" || review?.status === "needs_changes";
  const isPublishable = publishable?.publishable ?? false;

  return (
    <div style={{ padding: 24, maxWidth: 1000 }}>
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
          <h2 style={{ margin: "0 0 4px" }}>Short {short.id.slice(0, 8)}…</h2>
          <p style={{ margin: 0, color: "#555", fontSize: 13 }}>
            {short.status} · created {new Date(short.created_at).toLocaleString()}
          </p>
        </div>
        <div style={{ textAlign: "right" }}>
          <StatusBadge review={review} />
          {isApproved && (
            <div style={{ marginTop: 6, color: "green", fontWeight: "bold" }}>
              ✓ READY TO PUBLISH
            </div>
          )}
          {isPublishable && !isApproved && (
            <div style={{ marginTop: 6, color: "#888", fontSize: 13 }}>
              (publishable but not yet approved)
            </div>
          )}
          {!isApproved && !isRejected && !canReview && short.status === "completed" && (
            <div style={{ marginTop: 6, color: "#888", fontSize: 13 }}>
              Not approved
            </div>
          )}
        </div>
      </div>

      {/* Video preview */}
      {short.output_path ? (
        <div style={{ marginBottom: 20 }}>
          <video
            key={short.id}
            controls
            src={`${API}/shorts/${shortId}/media/video`}
            style={{ width: "100%", maxWidth: 480, background: "#000" }}
          />
          {thumbnail ? (
            <img
              src={`${API}/shorts/${shortId}/media/thumbnail`}
              alt="Thumbnail"
              style={{
                display: "block",
                marginTop: 8,
                maxWidth: 240,
                border: "1px solid #ccc",
              }}
            />
          ) : null}
        </div>
      ) : (
        <p style={{ color: "#888" }}>No output yet.</p>
      )}

      {/* Tabs */}
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        {(["review", "script", "versions"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            style={{
              fontWeight: tab === t ? "bold" : "normal",
              borderBottom:
                tab === t ? "2px solid #0066cc" : "2px solid transparent",
              background: "none",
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
          {/* Metadata row */}
          <table style={{ fontSize: 13, marginBottom: 16, width: "100%" }}>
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
                  <td style={{ color: "#555", paddingRight: 12, whiteSpace: "nowrap" }}>
                    {label}
                  </td>
                  <td>{value}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {/* Publishability */}
          {publishable && !publishable.publishable && (
            <div
              style={{
                background: "#fff8f0",
                border: "1px solid #f90",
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
          {short.status === "completed" && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {!review && (
                <button onClick={startReview} disabled={busy}>
                  Start Review
                </button>
              )}
              {isReviewing && !isApproved && (
                <>
                  <button
                    onClick={approve}
                    disabled={busy}
                    style={{ background: "#d4edda", borderColor: "green" }}
                  >
                    Approve
                  </button>
                  <button
                    onClick={doReject}
                    disabled={busy}
                    style={{ background: "#f8d7da", borderColor: "crimson" }}
                  >
                    Reject
                  </button>
                  <button onClick={doRequestChanges} disabled={busy}>
                    Request Changes
                  </button>
                </>
              )}
              {short.status === "completed" && (
                <button onClick={updateNotes} disabled={busy}>
                  Save Notes
                </button>
              )}
              <button
                onClick={regenerate}
                disabled={busy}
                style={{ color: "#555" }}
              >
                Regenerate
              </button>
              <button
                onClick={rerender}
                disabled={busy}
                style={{ color: "#555" }}
                title="New version with the same script — unchanged artifacts are reused"
              >
                Re-render
              </button>
              {captions ? (
                <button
                  onClick={regenCaptions}
                  disabled={busy}
                  style={{ color: "#555" }}
                >
                  Regenerate Captions
                </button>
              ) : null}
              {thumbnail ? (
                <button
                  onClick={regenThumbnail}
                  disabled={busy}
                  style={{ color: "#555" }}
                >
                  Regenerate Thumbnail
                </button>
              ) : null}
            </div>
          )}

          {/* Feedback */}
          {actionMsg && (
            <p style={{ color: "green", fontSize: 13, marginTop: 8 }}>
              {actionMsg}
            </p>
          )}
          {actionError && (
            <p style={{ color: "crimson", fontSize: 13, marginTop: 8 }}>
              {actionError}
            </p>
          )}

          {/* ---- Publish to YouTube (server-authoritative gates) ---- */}
          {short.status === "completed" && (
            <div
              style={{
                marginTop: 24,
                borderTop: "1px solid #ddd",
                paddingTop: 16,
              }}
            >
              <h3 style={{ fontSize: 14, marginBottom: 8 }}>
                Publish to YouTube
              </h3>
              {!ytConn && <p style={{ color: "#888", fontSize: 13 }}>Loading…</p>}
              {ytConn?.status !== "connected" && (
                <p style={{ fontSize: 13 }}>
                  Not connected.{" "}
                  <a href="/settings#youtube">Connect YouTube in Settings</a>.
                </p>
              )}
              {ytConn?.status === "connected" && !isPublishable && (
                <p style={{ fontSize: 13, color: "#a60" }}>
                  Upload disabled — this version is not publishable. See the
                  reasons above.
                </p>
              )}
              {ytConn?.status === "connected" && isPublishable && (
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <input
                    value={ytTitle}
                    onChange={(e) => setYtTitle(e.target.value)}
                    placeholder="YouTube title (required)"
                    maxLength={100}
                    style={{ fontSize: 13, flex: 1 }}
                  />
                  <button onClick={uploadToYouTube} disabled={busy || ytBusy}>
                    Upload to YouTube
                  </button>
                </div>
              )}
              {ytMsg && (
                <p style={{ color: "green", fontSize: 13 }}>{ytMsg}</p>
              )}
              {ytError && (
                <p style={{ color: "crimson", fontSize: 13 }}>{ytError}</p>
              )}
              {ytUploads && ytUploads.length > 0 && (
                <table style={{ fontSize: 13, width: "100%", marginTop: 8 }}>
                  <thead>
                    <tr>
                      <th align="left">Status</th>
                      <th align="left">Video</th>
                      <th align="left">Thumbnail</th>
                      <th align="left">Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ytUploads.map((u) => (
                      <tr key={u.id}>
                        <td>
                          {u.status}
                          {u.failure_reason && (
                            <span title={u.failure_reason} style={{ color: "crimson" }}>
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
                          {u.created_at
                            ? new Date(u.created_at).toLocaleString()
                            : "—"}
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
            <p style={{ color: "#888" }}>No narration segments.</p>
          ) : (
            <>
              <p style={{ fontSize: 13, color: "#555", marginBottom: 8 }}>
                Edit segment text. Timings will be recomputed when you save.
              </p>
              {scriptSegments.map((text, i) => (
                <div key={i} style={{ marginBottom: 8 }}>
                  <label
                    style={{ fontSize: 12, color: "#555", display: "block" }}
                  >
                    Segment {i + 1}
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
                <p style={{ color: "crimson", fontSize: 13 }}>{editError}</p>
              )}
              <button onClick={doEditScript} disabled={busy}>
                Save Script &amp; Start New Version
              </button>
              {actionMsg && (
                <p style={{ color: "green", fontSize: 13, marginTop: 8 }}>
                  {actionMsg}
                </p>
              )}
              {actionError && (
                <p style={{ color: "crimson", fontSize: 13, marginTop: 8 }}>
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
            <p style={{ color: "#888" }}>Loading…</p>
          ) : versions.length === 0 ? (
            <p style={{ color: "#888" }}>No versions.</p>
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
  );
}
