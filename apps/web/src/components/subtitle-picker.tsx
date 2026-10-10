'use client';

/**
 * Transcript-source picker.
 *
 * After a video is imported the backend detects every subtitle track it can
 * read (embedded streams + sidecar files). If more than one is usable the
 * user MUST choose which one becomes the transcript — or opt for audio
 * transcription (faster-whisper) instead. With zero tracks the UI explains
 * why and offers whisper as the only route.
 *
 * Shared pieces (used by BOTH the workspace modal and the guided wizard):
 *  - useSubtitleTracks(sourceId)  — load detection results
 *  - defaultChoice(data)          — sensible preselection
 *  - SubtitleTrackFields          — the radio UI (controlled)
 *  - selectionBody(choice)        — POST payload builder
 *
 * The choice is persisted on the source (POST /sources/{id}/subtitle-selection
 * ) and stamped into every Short's requirements, so reruns and regenerations
 * provably reuse the same transcript source.
 */

import { useCallback, useEffect, useState } from 'react';

import { api } from '@/lib/api';

/* ── Shapes mirrored from the backend (subtitles/detect.py) ────────────── */

export type SubtitleTrack = {
  id: string;
  origin: 'embedded' | 'external';
  stream_index: number | null;
  filename: string | null;
  codec: string;
  language: string | null;
  language_label: string | null;
  title: string | null;
  is_default: boolean;
  is_forced: boolean;
  extractable: boolean;
  label: string;
};

export type SubtitleTracksResponse = {
  tracks: SubtitleTrack[];
  status: 'no_subtitles' | 'single' | 'multiple';
  selection: Record<string, unknown> | null;
  audio_transcription_available: boolean;
};

export type StoredSelection = {
  method?: 'subtitle_track' | 'transcription';
  track?: SubtitleTrack | null;
  auto?: boolean;
};

/** Sentinel choice id meaning "transcribe the audio with faster-whisper". */
export const TRANSCRIBE_ID = '__transcribe_audio__';

/** POST /subtitle-selection body for a given choice id. */
export function selectionBody(choice: string): {
  method: 'subtitle_track' | 'transcription';
  track_id?: string;
} {
  return choice === TRANSCRIBE_ID
    ? { method: 'transcription' }
    : { method: 'subtitle_track', track_id: choice };
}

/** Human one-liner for a source's stored selection (Generate modal note). */
export function subtitleNote(
  selection: StoredSelection | Record<string, unknown> | undefined | null,
): string | null {
  const sel = selection as StoredSelection | null | undefined;
  if (!sel || !sel.method) return null;
  if (sel.method === 'transcription') {
    return 'Transcript source: audio transcription (faster-whisper). Change it via the source’s Analyze step.';
  }
  const label = sel.track?.label ?? 'the selected subtitle track';
  return `Transcript source: ${label}${sel.auto ? ' (picked automatically — the only track found)' : ''}.`;
}

/* ── Data hook + default preselection ───────────────────────────────────── */

export function useSubtitleTracks(sourceId: string | null) {
  const [data, setData] = useState<SubtitleTracksResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => {
    if (!sourceId) return;
    setError(null);
    api<SubtitleTracksResponse>(`/sources/${sourceId}/subtitle-tracks`)
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [sourceId]);

  useEffect(() => {
    reload();
  }, [reload]);

  return { data, error, reload };
}

/** Sensible preselection: stored choice > single track > audio fallback. */
export function defaultChoice(data: SubtitleTracksResponse): string {
  const usable = (Array.isArray(data?.tracks) ? data.tracks : []).filter((t) => t && t.extractable);
  const stored = data?.selection as StoredSelection | null;
  if (stored?.method === 'transcription') return TRANSCRIBE_ID;
  if (
    stored?.method === 'subtitle_track' &&
    stored.track &&
    usable.some((t) => t.id === stored.track?.id)
  ) {
    return stored.track.id;
  }
  if (usable.length === 1) return usable[0].id;
  return TRANSCRIBE_ID;
}

/* ── Controlled radio UI (modal + wizard share this) ────────────────────── */

type FieldsProps = {
  data: SubtitleTracksResponse;
  choice: string;
  onChoice: (choice: string) => void;
  /** Radio group name — pass a unique value when two instances coexist. */
  name?: string;
};

export function SubtitleTrackFields({
  data,
  choice,
  onChoice,
  name = 'sub-track',
}: FieldsProps) {
  const tracks = Array.isArray(data?.tracks) ? data.tracks : [];
  const usable = tracks.filter((t) => t && t.extractable);
  const blocked = tracks.filter((t) => t && !t.extractable);

  return (
    <div className="gen-config">
      <fieldset className="gen-config-group">
        <legend>Subtitle tracks</legend>
        {usable.length === 0 ? (
          <p className="hint" style={{ margin: '4px 0' }}>
            No readable subtitles were found in this video (no embedded
            text tracks and no matching .srt/.vtt/.ass sidecar file). Use
            audio transcription below — it takes a moment longer but works
            on any video.
          </p>
        ) : (
          usable.map((t) => (
            <label key={t.id} className="field">
              <input type="radio" name={name} checked={choice === t.id}
                onChange={() => onChoice(t.id)} />
              {' '}{t.label}
              {t.is_default && <span className="badge muted">default</span>}
            </label>
          ))
        )}
        {blocked.length > 0 && (
          <p className="hint" style={{ margin: '4px 0' }}>
            Ignored (image-based subtitles cannot become text):{' '}
            {blocked.map((t) => t.label).join(', ')}
          </p>
        )}
      </fieldset>
      <fieldset className="gen-config-group">
        <legend>Audio alternative</legend>
        <label className="field">
          <input type="radio" name={name}
            checked={choice === TRANSCRIBE_ID}
            onChange={() => onChoice(TRANSCRIBE_ID)} />
          {' '}Transcribe the audio instead (faster-whisper) — slower, but
          works even without subtitles.
        </label>
      </fieldset>
    </div>
  );
}

/* ── Workspace modal wrapper (analyze 409-gate flow) ────────────────────── */

type ModalProps = {
  sourceId: string;
  filename: string;
  /** True when the source had no readable subtitles at all. */
  noSubtitles?: boolean;
  busy?: boolean;
  /** Called after the selection was saved successfully. */
  onDone: () => void;
  onClose: () => void;
};

export function SubtitlePickerModal({
  sourceId,
  filename,
  busy = false,
  onDone,
  onClose,
}: ModalProps) {
  const { data, error: loadError, reload } = useSubtitleTracks(sourceId);
  const [choice, setChoice] = useState<string>(TRANSCRIBE_ID);
  const [synced, setSynced] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (data && !synced) {
      setChoice(defaultChoice(data));
      setSynced(true);
    }
  }, [data, synced]);

  async function confirm() {
    setSaving(true);
    setError(null);
    try {
      await api(`/sources/${sourceId}/subtitle-selection`, {
        method: 'POST',
        json: selectionBody(choice),
      });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  const shownError = error ?? loadError;

  return (
    <dialog className="confirm-dialog gen-config-dialog" open
      onClose={onClose}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
      }}>
      <h3>Choose the transcript source</h3>
      <p className="muted" style={{ marginTop: 0 }}>
        {filename} — narration is built from this text. The choice is saved
        with the video, so every future Short from it reruns with the same
        transcript source.
      </p>
      {shownError && (
        <p className="hint" style={{ color: 'var(--err)' }}>
          {shownError}{' '}
          <button type="button" className="ghost sm" onClick={reload}>
            retry
          </button>
        </p>
      )}
      {!data && !shownError && (
        <p className="hint">Scanning for subtitles…</p>
      )}
      {data && (
        <SubtitleTrackFields data={data} choice={choice}
          onChoice={setChoice} />
      )}
      <div className="btn-row">
        <button onClick={() => void confirm()}
          disabled={busy || saving || data == null || !!shownError}>
          {saving ? 'Saving…' : 'Save and continue'}
        </button>
        <button type="button" className="ghost" onClick={onClose}
          disabled={busy || saving}>
          Cancel
        </button>
      </div>
    </dialog>
  );
}
