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
  language?: string | null;
  auto?: boolean;
};

export const TRANSCRIPTION_LANGUAGES: ReadonlyArray<{ code: string; label: string }> = [
  { code: '', label: 'Auto-detect (default)' },
  { code: 'en', label: 'English' },
  { code: 'hi', label: 'Hindi' },
  { code: 'gu', label: 'Gujarati' },
  { code: 'es', label: 'Spanish' },
  { code: 'fr', label: 'French' },
  { code: 'de', label: 'German' },
  { code: 'pt', label: 'Portuguese' },
  { code: 'it', label: 'Italian' },
  { code: 'ja', label: 'Japanese' },
  { code: 'ko', label: 'Korean' },
  { code: 'zh', label: 'Chinese' },
  { code: 'yue', label: 'Cantonese' },
  { code: 'ar', label: 'Arabic' },
  { code: 'ru', label: 'Russian' },
  { code: 'id', label: 'Indonesian' },
  { code: 'tr', label: 'Turkish' },
  { code: 'vi', label: 'Vietnamese' },
  { code: 'th', label: 'Thai' },
  { code: 'nl', label: 'Dutch' },
  { code: 'pl', label: 'Polish' },
  { code: 'ms', label: 'Malay' },
  { code: 'fa', label: 'Persian' },
  { code: 'fil', label: 'Filipino' },
];

/** Sentinel choice id meaning "transcribe the audio with faster-whisper". */
export const TRANSCRIBE_ID = '__transcribe_audio__';

/** POST /subtitle-selection body for a given choice id. */
export function selectionBody(choice: string, language?: string): {
  method: 'subtitle_track' | 'transcription';
  track_id?: string;
  language?: string | null;
} {
  if (choice === TRANSCRIBE_ID) {
    const trimmed = (language ?? '').trim();
    return { method: 'transcription', language: trimmed || null };
  }
  return { method: 'subtitle_track', track_id: choice };
}

/** Human one-liner for a source's stored selection (Generate modal note). */
export function subtitleNote(
  selection: StoredSelection | Record<string, unknown> | undefined | null,
): string | null {
  const sel = selection as StoredSelection | null | undefined;
  if (!sel || !sel.method) return null;
  if (sel.method === 'transcription') {
    const langEntry = sel.language
      ? TRANSCRIPTION_LANGUAGES.find((l) => l.code === sel.language)?.label ?? sel.language
      : null;
    const langSuffix = langEntry ? ` (${langEntry})` : '';
    return `Transcript source: audio transcription${langSuffix}. Change it via the source’s Analyze step.`;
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

/** Stored audio transcription language (empty string = auto-detect). */
export function defaultLanguage(data: SubtitleTracksResponse): string {
  const stored = data?.selection as StoredSelection | null;
  return typeof stored?.language === 'string' ? stored.language : '';
}

/* ── Controlled radio UI (modal + wizard share this) ────────────────────── */

type FieldsProps = {
  data: SubtitleTracksResponse;
  choice: string;
  onChoice: (choice: string) => void;
  language?: string;
  onLanguage?: (language: string) => void;
  /** Radio group name — pass a unique value when two instances coexist. */
  name?: string;
};

export function SubtitleTrackFields({
  data,
  choice,
  onChoice,
  language = '',
  onLanguage,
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
            <label key={t.id} className="subtitle-choice">
              <input type="radio" name={name} checked={choice === t.id}
                onChange={() => onChoice(t.id)} />
              <span>{t.label}</span>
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
        <label className="subtitle-choice">
          <input type="radio" name={name}
            checked={choice === TRANSCRIBE_ID}
            onChange={() => onChoice(TRANSCRIBE_ID)} />
          <span>Transcribe the audio instead — slower, but works even without subtitles.</span>
        </label>
        {choice === TRANSCRIBE_ID && onLanguage && (
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
            <span className="hint" style={{ margin: 0 }}>Video audio language:</span>
            <select
              value={language}
              onChange={(e) => onLanguage(e.target.value)}
              aria-label="Video audio language"
            >
              {TRANSCRIPTION_LANGUAGES.map((l) => (
                <option key={l.code || 'auto'} value={l.code}>
                  {l.label}
                </option>
              ))}
            </select>
          </label>
        )}
      </fieldset>
    </div>
  );
}


