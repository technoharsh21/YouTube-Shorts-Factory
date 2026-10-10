'use client';

/**
 * Omni-Production Pack Configuration & Launch Modal.
 *
 * Provides a 1-click multi-format suite generator for 16 Shorts:
 * - 5x Hindi Highlight Moments (with Hindi narration & Devanagari subtitles)
 * - 5x English Highlight Moments (with English narration & styled subtitles)
 * - 1x Hindi Whole Episode Story Recap (75s narrative arc, muted source)
 * - 1x English Whole Episode Story Recap (75s narrative arc, muted source)
 * - 2x Popular Dialogue Punchline Shorts (preserved source audio 85% + captions)
 * - 2x Promo Teaser Shorts (fast-paced 20-30s cliffhanger hooks)
 */

import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';

import { api } from '@/lib/api';
import {
  bestVoiceForLanguage,
  FramingPreview,
  useGenerationOptions,
} from './generate-config';

export type ProductionPackModalProps = {
  sourceId: string;
  sourceFilename?: string;
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: (batchId: string) => void;
};

export type ProductionPackResponse = {
  batch_id: string;
  total_shorts_queued: number;
  breakdown: {
    hindi_moments: number;
    english_moments: number;
    hindi_recap: number;
    english_recap: number;
    popular_dialogues: number;
    promo_teasers: number;
  };
  shorts: Array<{
    short_id: string;
    category: string;
    language: string;
    duration_s: number;
    start_s: number;
    end_s: number;
    title: string;
  }>;
};

const FRAMING_OPTIONS = [
  {
    value: 'centered',
    label: 'Centered Blur (Recommended)',
    desc: 'Original 16:9 video centered with gaussian-blurred background fill (matches episode recap layout).',
  },
  {
    value: 'smart',
    label: 'Smart Reframe',
    desc: 'Dynamic subject/face-tracked framing cropped to 9:16 vertical.',
  },
  {
    value: 'presentation',
    label: 'Card Presentation',
    desc: '94% inset video card with clean borders and ambient background blur.',
  },
  {
    value: 'full_bleed',
    label: 'Full Bleed 9:16',
    desc: 'Full-bleed edge-to-edge crop filling vertical canvas completely.',
  },
  {
    value: 'top_bottom',
    label: 'Top & Bottom',
    desc: 'Video in upper half with dedicated caption reading zone below.',
  },
] as const;

export function ProductionPackModal({
  sourceId,
  sourceFilename,
  isOpen,
  onClose,
  onSuccess,
}: ProductionPackModalProps) {
  const router = useRouter();
  const genOptions = useGenerationOptions();
  const voices = genOptions.data?.voices ?? [];

  // 1. Pack Content Toggles and Counts
  const [includeHindiMoments, setIncludeHindiMoments] = useState(true);
  const [hindiMomentsCount, setHindiMomentsCount] = useState(5);

  const [includeEnglishMoments, setIncludeEnglishMoments] = useState(true);
  const [englishMomentsCount, setEnglishMomentsCount] = useState(5);

  const [includeHindiRecap, setIncludeHindiRecap] = useState(true);
  const [includeEnglishRecap, setIncludeEnglishRecap] = useState(true);
  const [recapDuration, setRecapDuration] = useState(75);

  const [includeDialogues, setIncludeDialogues] = useState(true);
  const [dialoguesCount, setDialoguesCount] = useState(2);

  const [includeTeasers, setIncludeTeasers] = useState(true);
  const [teasersCount, setTeasersCount] = useState(2);

  // 2. Framing & Trimming
  const [framing, setFraming] = useState<'centered' | 'smart' | 'full_bleed' | 'presentation' | 'top_bottom'>('centered');
  const [introSkip, setIntroSkip] = useState(0);
  const [outroSkip, setOutroSkip] = useState(0);
  const [captionsEnabled, setCaptionsEnabled] = useState(true);

  // 3. Voices
  const [hindiVoice, setHindiVoice] = useState('');
  const [englishVoice, setEnglishVoice] = useState('');

  // 4. UI State
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Auto-pair default voices when options load
  useEffect(() => {
    if (voices.length > 0) {
      if (!hindiVoice) {
        setHindiVoice(bestVoiceForLanguage(voices, 'hi'));
      }
      if (!englishVoice) {
        setEnglishVoice(bestVoiceForLanguage(voices, 'en'));
      }
    }
  }, [voices, hindiVoice, englishVoice]);

  // Calculate total count
  const totalCount = useMemo(() => {
    let count = 0;
    if (includeHindiMoments) count += hindiMomentsCount;
    if (includeEnglishMoments) count += englishMomentsCount;
    if (includeHindiRecap) count += 1;
    if (includeEnglishRecap) count += 1;
    if (includeDialogues) count += dialoguesCount;
    if (includeTeasers) count += teasersCount;
    return count;
  }, [
    includeHindiMoments,
    hindiMomentsCount,
    includeEnglishMoments,
    englishMomentsCount,
    includeHindiRecap,
    includeEnglishRecap,
    includeDialogues,
    dialoguesCount,
    includeTeasers,
    teasersCount,
  ]);

  if (!isOpen) return null;

  async function handleLaunch() {
    if (totalCount <= 0) {
      setError('Please select at least one format to generate in the pack.');
      return;
    }
    setSubmitting(true);
    setError(null);

    try {
      const payload = {
        include_hindi_moments: includeHindiMoments,
        hindi_moments_count: hindiMomentsCount,
        include_english_moments: includeEnglishMoments,
        english_moments_count: englishMomentsCount,
        include_hindi_recap: includeHindiRecap,
        include_english_recap: includeEnglishRecap,
        recap_duration_s: recapDuration,
        include_popular_dialogues: includeDialogues,
        dialogues_count: dialoguesCount,
        include_promo_teasers: includeTeasers,
        teasers_count: teasersCount,
        intro_skip_s: introSkip,
        outro_skip_s: outroSkip,
        hindi_voice: hindiVoice || undefined,
        english_voice: englishVoice || undefined,
        render_framing: framing,
        render_encoder: 'cpu',
        captions_enabled: captionsEnabled,
      };

      const res = await api<ProductionPackResponse>(
        `/sources/${sourceId}/production-pack`,
        {
          method: 'POST',
          json: payload,
        },
      );

      if (onSuccess) {
        onSuccess(res.batch_id);
      } else {
        router.push(`/batches/${res.batch_id}`);
      }
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <dialog
      className="confirm-dialog gen-config-dialog"
      open
      onClose={onClose}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
      }}
      style={{ maxWidth: 840, width: '95vw', maxHeight: '90vh', overflowY: 'auto' }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
        <h2 style={{ margin: 0, fontSize: '1.25rem', display: 'flex', alignItems: 'center', gap: 8 }}>
          <span>📦</span>
          <span>1-Click Omni-Production Pack</span>
        </h2>
        <span
          style={{
            background: 'linear-gradient(135deg, #7c3aed 0%, #4f46e5 100%)',
            color: '#fff',
            fontSize: 12,
            fontWeight: 700,
            padding: '3px 10px',
            borderRadius: 20,
          }}
        >
          {totalCount} Shorts Suite
        </span>
      </div>

      <p className="muted" style={{ margin: '0 0 16px', fontSize: 13 }}>
        Generate an all-in-one multi-format production package from{' '}
        <strong>{sourceFilename || 'this source'}</strong> in a single click.
      </p>

      {error && (
        <div
          style={{
            background: 'rgba(239, 68, 68, 0.15)',
            border: '1px solid rgba(239, 68, 68, 0.4)',
            color: '#f87171',
            borderRadius: 8,
            padding: '8px 12px',
            marginBottom: 16,
            fontSize: 13,
          }}
        >
          {error}
        </div>
      )}

      {/* 1. Formats Matrix Grid */}
      <fieldset className="gen-config-group" style={{ marginBottom: 14 }}>
        <legend>Pack Formats & Counts</legend>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 12 }}>
          {/* Hindi Moments */}
          <div
            style={{
              padding: '10px 12px',
              border: includeHindiMoments ? '1px solid var(--accent)' : '1px solid var(--border)',
              borderRadius: 8,
              background: includeHindiMoments ? 'rgba(99, 102, 241, 0.08)' : 'var(--panel-2)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label style={{ fontWeight: 600, fontSize: 13, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={includeHindiMoments}
                  onChange={(e) => setIncludeHindiMoments(e.target.checked)}
                />
                🇮🇳 Hindi Moments
              </label>
              {includeHindiMoments && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  {[3, 5, 8].map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={`chip ${hindiMomentsCount === n ? 'active' : 'ghost'}`}
                      style={{ padding: '2px 6px', fontSize: 11 }}
                      onClick={() => setHindiMomentsCount(n)}
                    >
                      {n}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <p className="muted" style={{ fontSize: 11, margin: '4px 0 0 20px' }}>
              Top highlight moments with Hindi script & Devanagari subtitles.
            </p>
          </div>

          {/* English Moments */}
          <div
            style={{
              padding: '10px 12px',
              border: includeEnglishMoments ? '1px solid var(--accent)' : '1px solid var(--border)',
              borderRadius: 8,
              background: includeEnglishMoments ? 'rgba(99, 102, 241, 0.08)' : 'var(--panel-2)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label style={{ fontWeight: 600, fontSize: 13, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={includeEnglishMoments}
                  onChange={(e) => setIncludeEnglishMoments(e.target.checked)}
                />
                🇬🇧 English Moments
              </label>
              {includeEnglishMoments && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  {[3, 5, 8].map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={`chip ${englishMomentsCount === n ? 'active' : 'ghost'}`}
                      style={{ padding: '2px 6px', fontSize: 11 }}
                      onClick={() => setEnglishMomentsCount(n)}
                    >
                      {n}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <p className="muted" style={{ fontSize: 11, margin: '4px 0 0 20px' }}>
              Top highlight moments with English script & styled word captions.
            </p>
          </div>

          {/* Hindi Recap */}
          <div
            style={{
              padding: '10px 12px',
              border: includeHindiRecap ? '1px solid var(--accent)' : '1px solid var(--border)',
              borderRadius: 8,
              background: includeHindiRecap ? 'rgba(99, 102, 241, 0.08)' : 'var(--panel-2)',
            }}
          >
            <label style={{ fontWeight: 600, fontSize: 13, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={includeHindiRecap}
                onChange={(e) => setIncludeHindiRecap(e.target.checked)}
              />
              🇮🇳 Hindi Story Recap (1x)
            </label>
            <p className="muted" style={{ fontSize: 11, margin: '4px 0 0 20px' }}>
              Whole-episode narrative story arc in Hindi with muted source audio.
            </p>
          </div>

          {/* English Recap */}
          <div
            style={{
              padding: '10px 12px',
              border: includeEnglishRecap ? '1px solid var(--accent)' : '1px solid var(--border)',
              borderRadius: 8,
              background: includeEnglishRecap ? 'rgba(99, 102, 241, 0.08)' : 'var(--panel-2)',
            }}
          >
            <label style={{ fontWeight: 600, fontSize: 13, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={includeEnglishRecap}
                onChange={(e) => setIncludeEnglishRecap(e.target.checked)}
              />
              🇬🇧 English Story Recap (1x)
            </label>
            <p className="muted" style={{ fontSize: 11, margin: '4px 0 0 20px' }}>
              Whole-episode narrative story arc in English with muted source audio.
            </p>
          </div>

          {/* Popular Dialogues */}
          <div
            style={{
              padding: '10px 12px',
              border: includeDialogues ? '1px solid var(--accent)' : '1px solid var(--border)',
              borderRadius: 8,
              background: includeDialogues ? 'rgba(99, 102, 241, 0.08)' : 'var(--panel-2)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label style={{ fontWeight: 600, fontSize: 13, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={includeDialogues}
                  onChange={(e) => setIncludeDialogues(e.target.checked)}
                />
                💬 Dialogue Punchlines
              </label>
              {includeDialogues && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  {[1, 2, 3].map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={`chip ${dialoguesCount === n ? 'active' : 'ghost'}`}
                      style={{ padding: '2px 6px', fontSize: 11 }}
                      onClick={() => setDialoguesCount(n)}
                    >
                      {n}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <p className="muted" style={{ fontSize: 11, margin: '4px 0 0 20px' }}>
              Dialogue-dense moments with preserved original audio (85%) & punchline captions.
            </p>
          </div>

          {/* Promo Teasers */}
          <div
            style={{
              padding: '10px 12px',
              border: includeTeasers ? '1px solid var(--accent)' : '1px solid var(--border)',
              borderRadius: 8,
              background: includeTeasers ? 'rgba(99, 102, 241, 0.08)' : 'var(--panel-2)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label style={{ fontWeight: 600, fontSize: 13, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={includeTeasers}
                  onChange={(e) => setIncludeTeasers(e.target.checked)}
                />
                🎬 Promo Teasers
              </label>
              {includeTeasers && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  {[1, 2, 3].map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={`chip ${teasersCount === n ? 'active' : 'ghost'}`}
                      style={{ padding: '2px 6px', fontSize: 11 }}
                      onClick={() => setTeasersCount(n)}
                    >
                      {n}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <p className="muted" style={{ fontSize: 11, margin: '4px 0 0 20px' }}>
              High-motion 20–30s fast-paced cliffhangers with CTA hook.
            </p>
          </div>
        </div>
      </fieldset>

      {/* 2. Visual Framing Strategy with Wireframe Preview */}
      <fieldset className="gen-config-group" style={{ marginBottom: 14 }}>
        <legend>Visual Framing & Layout</legend>

        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
          <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div className="btn-row" style={{ margin: 0, gap: 6, flexWrap: 'wrap' }}>
              {FRAMING_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  className={`chip ${framing === opt.value ? 'active' : 'ghost'}`}
                  style={{
                    padding: '6px 10px',
                    fontSize: 12,
                    fontWeight: framing === opt.value ? 600 : 400,
                    cursor: 'pointer',
                    border: framing === opt.value ? '1px solid var(--accent)' : '1px solid var(--border)',
                    background: framing === opt.value ? 'var(--accent-dim)' : 'transparent',
                  }}
                  onClick={() => setFraming(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <div className="hint" style={{ fontSize: 12, marginTop: 4 }}>
              {FRAMING_OPTIONS.find((o) => o.value === framing)?.desc}
            </div>

            <div style={{ marginTop: 6 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={captionsEnabled}
                  onChange={(e) => setCaptionsEnabled(e.target.checked)}
                />
                <span>Burn synchronized word-by-word subtitles onto all generated Shorts</span>
              </label>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4 }}>
            <FramingPreview framing={framing} />
            <span style={{ fontSize: 10, color: 'var(--muted, #888)', fontWeight: 600 }}>9:16 Preview</span>
          </div>
        </div>
      </fieldset>

      {/* 3. Audio & Voice Settings */}
      <fieldset className="gen-config-group" style={{ marginBottom: 14 }}>
        <legend>Voiceover Models</legend>
        <div className="grid cols-2" style={{ gap: 12 }}>
          <div className="field">
            <label htmlFor="pack-hi-voice">🇮🇳 Hindi Voice</label>
            <select
              id="pack-hi-voice"
              value={hindiVoice}
              onChange={(e) => setHindiVoice(e.target.value)}
            >
              <option value="">Auto (Pratham - Male, Hindi)</option>
              {voices
                .filter((v) => (v.language ?? '') === 'hi')
                .map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
            </select>
          </div>

          <div className="field">
            <label htmlFor="pack-en-voice">🇬🇧 English Voice</label>
            <select
              id="pack-en-voice"
              value={englishVoice}
              onChange={(e) => setEnglishVoice(e.target.value)}
            >
              <option value="">Auto (en_US-ryan-high)</option>
              {voices
                .filter((v) => (v.language ?? '') === 'en')
                .map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label} {v.is_default ? '(default)' : ''}
                  </option>
                ))}
            </select>
          </div>
        </div>
      </fieldset>

      {/* 4. Trimming & Recaps Timing */}
      <fieldset className="gen-config-group" style={{ marginBottom: 16 }}>
        <legend>Timeline Trimming & Recap Duration</legend>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
          <div className="field">
            <label htmlFor="pack-intro-skip">Skip Intro (s)</label>
            <input
              id="pack-intro-skip"
              type="number"
              min={0}
              max={600}
              step={5}
              value={introSkip}
              onChange={(e) => setIntroSkip(Math.max(0, Number(e.target.value) || 0))}
            />
            <div className="hint">Ignore opening credits</div>
          </div>

          <div className="field">
            <label htmlFor="pack-outro-skip">Skip Outro (s)</label>
            <input
              id="pack-outro-skip"
              type="number"
              min={0}
              max={600}
              step={5}
              value={outroSkip}
              onChange={(e) => setOutroSkip(Math.max(0, Number(e.target.value) || 0))}
            />
            <div className="hint">Ignore ending credits</div>
          </div>

          <div className="field">
            <label htmlFor="pack-recap-dur">Recap Length (s)</label>
            <input
              id="pack-recap-dur"
              type="number"
              min={30}
              max={180}
              step={5}
              value={recapDuration}
              onChange={(e) => setRecapDuration(Math.max(30, Math.min(180, Number(e.target.value) || 75)))}
            />
            <div className="hint">Story recap length</div>
          </div>
        </div>
      </fieldset>

      {/* Footer Action Buttons */}
      <div className="btn-row" style={{ justifyContent: 'flex-end', gap: 10 }}>
        <button type="button" className="ghost" onClick={onClose} disabled={submitting}>
          Cancel
        </button>
        <button
          type="button"
          onClick={handleLaunch}
          disabled={submitting || totalCount <= 0}
          style={{
            background: 'linear-gradient(135deg, var(--accent) 0%, #7c3aed 100%)',
            color: '#fff',
            fontWeight: 700,
            padding: '8px 20px',
            fontSize: 14,
            boxShadow: '0 2px 10px rgba(124, 58, 237, 0.4)',
          }}
        >
          {submitting
            ? 'Launching Pack…'
            : `🚀 Generate Production Pack (${totalCount} Shorts)`}
        </button>
      </div>
    </dialog>
  );
}
