'use client';

/**
 * Shared "Generate Short" configuration form.
 *
 * ONE form drives single-Short generation (project workspace, candidate
 * list) AND batch generation, mirroring the backend `GenerationConfig`
 * (shorts_factory/generation.py) one field per field. Only fields the user
 * actually changes are sent ("inherit the server default" stays absent from
 * the request, so untouched renders keep byte-identical behavior).
 *
 * The server is authoritative: options + default values come from
 * GET /generation/config-options, and POST-side validation re-checks
 * everything (preset existence, voice existence, duration coherence).
 */

import { useEffect, useMemo, useState } from 'react';

import { useApi } from '@/lib/api';

/* ── Shapes mirrored from the backend ──────────────────────────────────── */

export type GenerationConfig = {
  min_duration_s?: number;
  max_duration_s?: number;
  intro_skip_s?: number;
  outro_skip_s?: number;
  render_profile?: string;
  render_framing?: 'centered' | 'smart' | 'full_bleed' | 'presentation' | 'top_bottom' | 'blurred_background';
  render_encoder?: 'cpu' | 'nvenc' | 'auto';
  captions_enabled?: boolean;
  narration_voice?: string;
  output_language?: string;
  speech_rate?: number;
  tone?: string;
  custom_instruction?: string;
  source_audio_volume?: number;
  narration_audio_volume?: number;
  ai_director_enabled?: boolean;
};

type ProfileOption = {
  name: string;
  version: number;
  layout: string;
  caption_enabled: boolean;
  source_volume: number;
  narration_volume: number;
  ducking: boolean;
};

type VoiceOption = {
  id: string;
  label: string;
  is_default: boolean;
  language?: string;
  quality?: string;
};

type ConfigOptions = {
  profiles: ProfileOption[];
  voices: VoiceOption[];
  /** Languages with at least one installed voice (always includes en). */
  languages?: { code: string; label: string }[];
  defaults: Required<Omit<GenerationConfig, 'min_duration_s' | 'max_duration_s' | 'intro_skip_s' | 'outro_skip_s'>> & {
    min_duration_s: number;
    max_duration_s: number;
    intro_skip_s: number;
    outro_skip_s: number;
  };
};

/** Human label per preset name; unknown presets fall back to the name. */
const PROFILE_LABELS: Record<string, string> = {
  default_shorts: 'Default (clean, no burn-in)',
  captioned_shorts: 'Captioned (word captions)',
  clean_shorts: 'Clean full-bleed',
  reference_matched: 'Reference-matched (presentation, zooms, pacing, ducking)',
  production_shorts: 'Production (smart reframing + captions)',
  episode_recap: 'Episode recap (story narration, muted source)',
};

const FRAMING_LABELS: Record<string, string> = {
  centered: 'Centered (Fit 16:9, Blurred Background Fill)',
  smart: 'Smart (Subject-Tracked Dynamic Reframing)',
  full_bleed: 'Full Bleed (9:16 Vertical Crop / Fill)',
  presentation: 'Presentation Card (Inset Video + Deep Blur)',
  top_bottom: 'Top & Bottom (Video on Top, Space Below)',
};

const ENCODER_LABELS: Record<string, string> = {
  cpu: 'CPU (libx264, always works)',
  nvenc: 'GPU (NVENC, requires capable ffmpeg)',
  auto: 'Auto (GPU when available)',
};

/* Form state = every field visible; `buildConfig()` diffs against the
   server defaults to decide what counts as a change. */
type FormState = ConfigOptions['defaults'];

const DEFAULT_FORM: FormState = {
  min_duration_s: 15,
  max_duration_s: 60,
  intro_skip_s: 0,
  outro_skip_s: 0,
  render_profile: '',
  render_framing: 'centered',
  render_encoder: 'cpu',
  captions_enabled: false,
  narration_voice: '',
  output_language: 'en',
  speech_rate: 1,
  tone: '',
  custom_instruction: '',
  source_audio_volume: 0.06,
  narration_audio_volume: 1,
  ai_director_enabled: true,
};

export function useGenerationOptions() {
  return useApi<ConfigOptions>('/generation/config-options');
}

/** Diff the form against server defaults → minimal request config. */
export function buildConfig(
  form: FormState,
  defaults: FormState | null,
  opts: { skipDuration?: boolean; skipScript?: boolean } = {},
): GenerationConfig | undefined {
  const d = defaults ?? DEFAULT_FORM;
  const cfg: GenerationConfig = {};
  if (!opts.skipDuration) {
    if (form.min_duration_s !== d.min_duration_s) cfg.min_duration_s = form.min_duration_s;
    if (form.max_duration_s !== d.max_duration_s) cfg.max_duration_s = form.max_duration_s;
    if (form.intro_skip_s !== d.intro_skip_s) cfg.intro_skip_s = form.intro_skip_s;
    if (form.outro_skip_s !== d.outro_skip_s) cfg.outro_skip_s = form.outro_skip_s;
  }
  if (form.render_profile !== d.render_profile) cfg.render_profile = form.render_profile || undefined;
  if (form.render_framing !== d.render_framing) cfg.render_framing = form.render_framing;
  if (form.render_encoder !== d.render_encoder) cfg.render_encoder = form.render_encoder;
  if (form.captions_enabled !== d.captions_enabled) cfg.captions_enabled = form.captions_enabled;
  if (form.narration_voice !== d.narration_voice) cfg.narration_voice = form.narration_voice || undefined;
  if (form.output_language !== d.output_language) cfg.output_language = form.output_language;
  if (form.speech_rate !== d.speech_rate) cfg.speech_rate = form.speech_rate;
  if (!opts.skipScript) {
    if (form.tone.trim() !== d.tone.trim()) cfg.tone = form.tone.trim();
    if (form.custom_instruction.trim() !== d.custom_instruction.trim())
      cfg.custom_instruction = form.custom_instruction.trim();
  }
  if (form.source_audio_volume !== d.source_audio_volume)
    cfg.source_audio_volume = form.source_audio_volume;
  if (form.narration_audio_volume !== d.narration_audio_volume)
    cfg.narration_audio_volume = form.narration_audio_volume;
  if (form.ai_director_enabled !== d.ai_director_enabled)
    cfg.ai_director_enabled = form.ai_director_enabled;
  // Drop undefined keys (e.g. preset cleared back to "server default").
  for (const k of Object.keys(cfg) as (keyof GenerationConfig)[]) {
    if (cfg[k] === undefined) delete cfg[k];
  }
  return Object.keys(cfg).length > 0 ? cfg : undefined;
}

/** Client-side mirror of the backend validators (instant feedback only). */
export function validateForm(form: FormState): string | null {
  if (!(form.min_duration_s > 0) || !(form.max_duration_s > 0)
    || form.min_duration_s >= form.max_duration_s) {
    return `Duration range invalid: min (${form.min_duration_s}s) must be > 0 and less than max (${form.max_duration_s}s).`;
  }
  if (form.speech_rate < 0.5 || form.speech_rate > 2) {
    return 'Speaking speed must be between 0.5x and 2x.';
  }
  if (form.source_audio_volume < 0 || form.source_audio_volume > 1) {
    return 'Source volume must be between 0 and 1.';
  }
  if (form.narration_audio_volume < 0 || form.narration_audio_volume > 2) {
    return 'Narration volume must be between 0 and 2.';
  }
  return null;
}

/** Quality rank for auto-pairing a voice with a language. */
const QUALITY_RANK: Record<string, number> = { high: 0, medium: 1, low: 2 };

/** Best voice for a language: server default first, then quality, then id.
 *  Empty string = "no voice for this language" (server default applies). */
export function bestVoiceForLanguage(voices: VoiceOption[], lang: string): string {
  const match = voices.filter((v) => (v.language ?? '') === lang);
  if (match.length === 0) return '';
  match.sort((a, b) =>
    (b.is_default ? 1 : 0) - (a.is_default ? 1 : 0)
    || (QUALITY_RANK[a.quality ?? ''] ?? 3) - (QUALITY_RANK[b.quality ?? ''] ?? 3)
    || a.id.localeCompare(b.id));
  return match[0].id;
}

export function FramingPreview({ framing = 'centered' }: { framing?: string }) {
  const isCentered = framing === 'centered' || framing === 'blurred_background';
  const isSmart = framing === 'smart';
  const isFullBleed = framing === 'full_bleed';
  const isPresentation = framing === 'presentation' || framing === 'card';
  const isTopBottom = framing === 'top_bottom';

  return (
    <div
      className="framing-preview-box"
      style={{
        width: 110,
        height: 195,
        borderRadius: 10,
        border: '2px solid var(--border, #333)',
        background: '#13151f',
        position: 'relative',
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        boxShadow: '0 4px 14px rgba(0,0,0,0.4)',
        flexShrink: 0,
        userSelect: 'none',
      }}
      title={`Framing layout: ${framing}`}
    >
      {/* Background layer representing blurred backdrop */}
      <div
        style={{
          position: 'absolute',
          inset: 0,
          background: isFullBleed
            ? 'linear-gradient(180deg, #1e293b 0%, #0f172a 100%)'
            : 'radial-gradient(circle, #312e81 0%, #0f172a 100%)',
          filter: isFullBleed ? 'none' : 'blur(3px)',
          opacity: isFullBleed ? 0.3 : 0.85,
        }}
      />

      {/* Blur pattern stripes */}
      {!isFullBleed && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            backgroundImage:
              'repeating-linear-gradient(45deg, rgba(255,255,255,0.05) 0, rgba(255,255,255,0.05) 4px, transparent 4px, transparent 8px)',
            opacity: 0.7,
          }}
        />
      )}

      {/* Top Label */}
      <div
        style={{
          position: 'absolute',
          top: 5,
          left: 4,
          right: 4,
          fontSize: 7.5,
          fontWeight: 700,
          textTransform: 'uppercase',
          letterSpacing: 0.4,
          color: '#cbd5e1',
          textAlign: 'center',
          zIndex: 2,
          background: 'rgba(0,0,0,0.65)',
          borderRadius: 3,
          padding: '1px 2px',
        }}
      >
        {isFullBleed ? '9:16 Full Bleed' : isTopBottom ? 'Blurred Bottom' : isPresentation ? 'Blurred Canvas' : 'Blurred Fill'}
      </div>

      {/* Center Video Content */}
      {isCentered && (
        <div
          style={{
            position: 'relative',
            width: '100%',
            height: 62, // 16:9 aspect inside 110 width
            background: 'linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 3,
            boxShadow: '0 2px 8px rgba(0,0,0,0.6)',
            borderTop: '1px solid rgba(255,255,255,0.3)',
            borderBottom: '1px solid rgba(255,255,255,0.3)',
          }}
        >
          <span style={{ fontSize: 8.5, fontWeight: 800, color: '#ffffff', textShadow: '0 1px 2px #000' }}>
            16:9 Video
          </span>
          <span style={{ fontSize: 7, color: 'rgba(255,255,255,0.9)' }}>
            Fit in Center
          </span>
        </div>
      )}

      {isPresentation && (
        <div
          style={{
            position: 'relative',
            width: '92%',
            height: 56,
            background: 'linear-gradient(135deg, #3b82f6 0%, #8b5cf6 100%)',
            borderRadius: 6,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 3,
            boxShadow: '0 4px 10px rgba(0,0,0,0.6)',
            border: '1.5px solid rgba(255,255,255,0.4)',
          }}
        >
          <span style={{ fontSize: 8.5, fontWeight: 800, color: '#ffffff' }}>Inset Card</span>
          <span style={{ fontSize: 7, color: 'rgba(255,255,255,0.9)' }}>94% Width</span>
        </div>
      )}

      {isFullBleed && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            background: 'linear-gradient(135deg, #10b981 0%, #059669 100%)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 3,
          }}
        >
          <span style={{ fontSize: 9.5, fontWeight: 800, color: '#ffffff' }}>Full 9:16 Frame</span>
          <span style={{ fontSize: 7.5, color: 'rgba(255,255,255,0.9)' }}>Zoom & Crop</span>
        </div>
      )}

      {isTopBottom && (
        <div
          style={{
            position: 'absolute',
            top: 0,
            left: 0,
            right: 0,
            height: 70,
            background: 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 3,
            borderBottom: '1.5px solid rgba(255,255,255,0.3)',
          }}
        >
          <span style={{ fontSize: 8.5, fontWeight: 800, color: '#ffffff' }}>Top Video</span>
          <span style={{ fontSize: 7, color: 'rgba(255,255,255,0.9)' }}>Caption area below</span>
        </div>
      )}

      {isSmart && (
        <div
          style={{
            position: 'relative',
            width: '100%',
            height: 85,
            background: 'linear-gradient(135deg, #ec4899 0%, #8b5cf6 100%)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 3,
            boxShadow: '0 2px 8px rgba(0,0,0,0.6)',
          }}
        >
          <span style={{ fontSize: 8.5, fontWeight: 800, color: '#ffffff' }}>Subject Tracked</span>
          <span style={{ fontSize: 7, color: 'rgba(255,255,255,0.9)' }}>Dynamic Reframe</span>
        </div>
      )}

      {/* Subtitles Area Indicator */}
      <div
        style={{
          position: 'absolute',
          bottom: 6,
          left: 6,
          right: 6,
          zIndex: 4,
          background: 'rgba(0,0,0,0.75)',
          borderRadius: 3,
          padding: '2px 3px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          border: '1px solid rgba(255,255,255,0.18)',
        }}
      >
        <span style={{ fontSize: 6.5, color: '#fde047', fontWeight: 700, letterSpacing: 0.2 }}>
          [ Subtitles ]
        </span>
      </div>
    </div>
  );
}

type PanelProps = {
  form: FormState;
  onChange: (next: FormState) => void;
  options: ConfigOptions | null;
  showDuration?: boolean;
  durationHint?: string;
  /** False when the host form owns tone / custom instruction itself
   *  (the batches page has these as batch requirements fields). */
  showScriptFields?: boolean;
};

/** The configuration form fields, grouped like the brief asks:
 *  duration · video style · narration · audio · generation options. */
export function GenerateConfigFields({
  form,
  onChange,
  options,
  showDuration = true,
  durationHint,
  showScriptFields = true,
}: PanelProps) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    onChange({ ...form, [key]: value });
  const profiles = options?.profiles ?? [];
  const voices = options?.voices ?? [];

  return (
    <div className="gen-config">
      {showDuration && (
        <fieldset className="gen-config-group">
          <legend>Short duration & Trim</legend>
          <div className="grid cols-2">
            <div className="field">
              <label htmlFor="gc-min">Min duration (s)</label>
              <input id="gc-min" type="number" min={1} max={179} step={1}
                value={form.min_duration_s}
                onChange={(e) => set('min_duration_s', Number(e.target.value))} />
            </div>
            <div className="field">
              <label htmlFor="gc-max">Max duration (s)</label>
              <input id="gc-max" type="number" min={2} max={180} step={1}
                value={form.max_duration_s}
                onChange={(e) => set('max_duration_s', Number(e.target.value))} />
            </div>
          </div>
          <div className="grid cols-2" style={{ marginTop: 8 }}>
            <div className="field">
              <label htmlFor="gc-intro">Skip intro / opening (s)</label>
              <input id="gc-intro" type="number" min={0} max={600} step={5}
                value={form.intro_skip_s ?? 0}
                onChange={(e) => set('intro_skip_s', Math.max(0, Number(e.target.value) || 0))} />
              <div className="hint">Skip opening theme & credits from video sampling.</div>
            </div>
            <div className="field">
              <label htmlFor="gc-outro">Skip outro / credits (s)</label>
              <input id="gc-outro" type="number" min={0} max={600} step={5}
                value={form.outro_skip_s ?? 0}
                onChange={(e) => set('outro_skip_s', Math.max(0, Number(e.target.value) || 0))} />
              <div className="hint">Skip ending credits & preview from video sampling.</div>
            </div>
          </div>
          {form.min_duration_s >= form.max_duration_s && (
            <div className="hint" style={{ color: 'var(--err)' }}>
              Min must be less than max.
            </div>
          )}
          {durationHint && <div className="hint">{durationHint}</div>}
        </fieldset>
      )}

      <fieldset className="gen-config-group">
        <legend>Video style & Framing</legend>
        <div className="field">
          <label htmlFor="gc-profile">Style (render preset)</label>
          <select id="gc-profile" value={form.render_profile}
            onChange={(e) => set('render_profile', e.target.value)}>
            <option value="">Server default{options ? '' : '…'}</option>
            {profiles.map((p) => (
              <option key={p.name} value={p.name}>
                {PROFILE_LABELS[p.name] ?? p.name}
              </option>
            ))}
          </select>
          <div className="hint">
            Captions, framing/layout, zoom punch-ins and pacing come from the
            style; the reference-matched style reproduces the reference edit
            recipe (presentation layout, ducked source audio, word captions).
          </div>
        </div>
        <div className="field">
          <label htmlFor="gc-captions">
            <input id="gc-captions" type="checkbox"
              checked={form.captions_enabled}
              onChange={(e) => set('captions_enabled', e.target.checked)} />
            {' '}Burn word captions{form.render_profile ? ' (overrides the style)' : ''}
          </label>
        </div>

        {/* Visual Framing selector with side-by-side wireframe layout preview */}
        <div className="field" style={{ marginTop: 10 }}>
          <label htmlFor="gc-framing">Framing & Layout Strategy</label>
          <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start', marginTop: 4 }}>
            <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 10 }}>
              <select id="gc-framing" value={form.render_framing}
                onChange={(e) => set('render_framing', e.target.value as FormState['render_framing'])}>
                {Object.entries(FRAMING_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
              <div className="btn-row" style={{ margin: 0, gap: 4, flexWrap: 'wrap' }}>
                {Object.keys(FRAMING_LABELS).map((k) => (
                  <button
                    key={k}
                    type="button"
                    className={`chip ${form.render_framing === k ? 'active' : 'ghost'}`}
                    style={{
                      padding: '4px 8px',
                      fontSize: 11,
                      cursor: 'pointer',
                      border: form.render_framing === k ? '1px solid var(--accent)' : '1px solid var(--border)',
                      background: form.render_framing === k ? 'var(--accent-dim)' : 'transparent',
                    }}
                    onClick={() => set('render_framing', k as FormState['render_framing'])}
                  >
                    {k === 'centered' ? 'Centered Blur' : k === 'smart' ? 'Smart Reframe' : k === 'full_bleed' ? 'Full Bleed' : k === 'presentation' ? 'Card Inset' : 'Top & Bottom'}
                  </button>
                ))}
              </div>
              <div className="hint">
                {form.render_framing === 'centered' && 'Original 16:9 widescreen video centered with gaussian-blurred background fill (same layout as episode recap).'}
                {form.render_framing === 'smart' && 'AI/Vision subject-tracking dynamic framing.'}
                {form.render_framing === 'full_bleed' && '9:16 full-bleed crop filling the entire canvas without letterboxing.'}
                {form.render_framing === 'presentation' && 'Presentation card layout with 94% width inset video and deep background blur.'}
                {form.render_framing === 'top_bottom' && 'Video pinned to top half of canvas with caption space below on blurred backdrop.'}
              </div>
              <div className="field" style={{ marginTop: 4 }}>
                <label htmlFor="gc-encoder">Encoder</label>
                <select id="gc-encoder" value={form.render_encoder}
                  onChange={(e) => set('render_encoder', e.target.value as FormState['render_encoder'])}>
                  {Object.entries(ENCODER_LABELS).map(([v, l]) => (
                    <option key={v} value={v}>{l}</option>
                  ))}
                </select>
              </div>
            </div>

            {/* Visual 9:16 layout wireframe mockup */}
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4 }}>
              <FramingPreview framing={form.render_framing} />
              <span style={{ fontSize: 10, color: 'var(--muted, #888)', fontWeight: 600 }}>9:16 Preview</span>
            </div>
          </div>
        </div>
      </fieldset>

      <fieldset className="gen-config-group">
        <legend>Narration</legend>
        <div className="grid cols-2">
          <div className="field">
            <label htmlFor="gc-language">Output language</label>
            <select id="gc-language" value={form.output_language}
              onChange={(e) => {
                const lang = e.target.value;
                const current = voices.find(
                  (v) => v.id === form.narration_voice);
                const currentLang = current?.language
                  ?? (form.narration_voice ? '' : 'en');
                const next = { ...form, output_language: lang };
                // Pair the voice with the language only when the current
                // voice does not already fit it (explicit choices survive).
                if (currentLang !== lang) {
                  next.narration_voice = bestVoiceForLanguage(voices, lang);
                }
                onChange(next);
              }}>
              {(options?.languages ?? [{ code: 'en', label: 'English' }])
                .map((l) => (
                  <option key={l.code} value={l.code}>{l.label}</option>
                ))}
            </select>
            <div className="hint">
              The narration script, voice and burned captions are produced in
              this language.
            </div>
          </div>
          <div className="field">
            <label htmlFor="gc-voice">Voice</label>
            <select id="gc-voice" value={form.narration_voice}
              onChange={(e) => set('narration_voice', e.target.value)}>
              <option value="">Server default</option>
              {voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}{v.language ? ` · ${v.language}` : ''}
                  {v.is_default ? ' (default)' : ''}
                </option>
              ))}
            </select>
            {!voices.some((v) => (v.language ?? '') === form.output_language)
              && form.output_language !== 'en' && (
              <div className="hint">
                No installed voice for this language yet — the server default
                voice will be used. Add a voice for it under
                runtime/piper-voices or on the AI and Models page.
              </div>
            )}
          </div>
        </div>
        <div className="grid cols-2">
          <div className="field">
            <label htmlFor="gc-rate">
              Speaking speed: {form.speech_rate.toFixed(2)}x
            </label>
            <input id="gc-rate" type="range" min={0.5} max={2} step={0.05}
              value={form.speech_rate}
              onChange={(e) => set('speech_rate', Number(e.target.value))} />
            <div className="hint">
              Faster narration also raises the word budget, so the script
              still fits the window.
            </div>
          </div>
        </div>
        {showScriptFields && (
          <>
            <div className="field">
              <label htmlFor="gc-tone">Commentary style / tone (optional)</label>
              <input id="gc-tone" type="text" value={form.tone}
                onChange={(e) => set('tone', e.target.value)}
                placeholder="e.g. energetic, dry humor, hype" />
            </div>
            <div className="field">
              <label htmlFor="gc-instruction">Custom instruction (optional)</label>
              <textarea id="gc-instruction" rows={2} value={form.custom_instruction}
                onChange={(e) => set('custom_instruction', e.target.value)}
                placeholder="Extra narration guidance" />
            </div>
          </>
        )}
      </fieldset>

      <fieldset className="gen-config-group">
        <legend>Audio</legend>
        <div className="field">
          <label htmlFor="gc-src">
            Source (original) audio: {Math.round(form.source_audio_volume * 100)}%
          </label>
          <input id="gc-src" type="range" min={0} max={1} step={0.01}
            value={form.source_audio_volume}
            onChange={(e) => set('source_audio_volume', Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="gc-nar">
            Narration volume: {Math.round(form.narration_audio_volume * 100)}%
          </label>
          <input id="gc-nar" type="range" min={0} max={2} step={0.05}
            value={form.narration_audio_volume}
            onChange={(e) => set('narration_audio_volume', Number(e.target.value))} />
        </div>
      </fieldset>

      <div className="field">
        <button type="button" className="secondary"
          onClick={() => setShowAdvanced((s) => !s)}>
          {showAdvanced ? 'Hide generation options' : 'Generation options'}
        </button>
        {showAdvanced && (
          <div style={{ marginTop: 8 }}>
            <div className="field">
              <label htmlFor="gc-director">
                <input id="gc-director" type="checkbox"
                  checked={form.ai_director_enabled}
                  onChange={(e) => set('ai_director_enabled', e.target.checked)} />
                {' '}AI Director editorial planning (shots, cuts, pacing)
              </label>
            </div>
            <div className="field">
              <button type="button" className="ghost"
                onClick={() => onChange({ ...(options?.defaults ?? DEFAULT_FORM) })}>
                Reset all to server defaults
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export type RecapSettings = {
  durationS: number;
  introSkipS: number;
  outroSkipS: number;
};

export type ModalProps = {
  title: string;
  confirmLabel: string;
  note?: string;
  showDuration?: boolean;
  durationHint?: string;
  isRecap?: boolean;
  busy?: boolean;
  onConfirm: (config: GenerationConfig | undefined, recapSettings?: RecapSettings) => void;
  onClose: () => void;
};

/** Modal wrapper used by the project workspace (Render short, Episode
 * recap). Opens via native <dialog>; closing cancels. */
export function GenerateShortModal({
  title,
  confirmLabel,
  note,
  showDuration = true,
  durationHint,
  isRecap = false,
  busy = false,
  onConfirm,
  onClose,
}: ModalProps) {
  const options = useGenerationOptions();
  const defaults = options.data?.defaults ?? DEFAULT_FORM;
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [synced, setSynced] = useState(false);
  const [recapDuration, setRecapDuration] = useState<number>(75);
  const [introSkip, setIntroSkip] = useState<number>(0);
  const [outroSkip, setOutroSkip] = useState<number>(0);

  // Prefill once the real server defaults arrive.
  useEffect(() => {
    if (options.data && !synced) {
      setForm(options.data.defaults);
      setSynced(true);
    }
  }, [options.data, synced]);

  const error = useMemo(() => validateForm(form), [form]);

  return (
    <dialog className="confirm-dialog gen-config-dialog" open
      onClose={onClose}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
      }}>
      <h3>{title}</h3>
      {note && <p className="muted" style={{ marginTop: 0 }}>{note}</p>}
      {options.loading && <p className="hint">Loading options…</p>}
      {options.error && (
        <p className="hint" style={{ color: 'var(--err)' }}>
          Cannot load generation options — defaults below.
        </p>
      )}

      {isRecap && (
        <fieldset className="gen-config-group" style={{ marginBottom: 12 }}>
          <legend>Story Window & Duration</legend>
          <div className="field" style={{ marginBottom: 10 }}>
            <label htmlFor="recap-dur">Target Short Duration (seconds)</label>
            <div className="flex items-center gap-2">
              <input
                id="recap-dur"
                type="number"
                min={30}
                max={180}
                step={5}
                value={recapDuration}
                onChange={(e) => setRecapDuration(Math.max(30, Math.min(180, Number(e.target.value) || 30)))}
                style={{ width: 90 }}
              />
              <div className="btn-row" style={{ margin: 0, gap: 4 }}>
                {[60, 75, 90, 100].map((d) => (
                  <button
                    key={d}
                    type="button"
                    className={`chip ${recapDuration === d ? 'active' : 'ghost'}`}
                    style={{
                      padding: '4px 10px',
                      fontSize: 12,
                      cursor: 'pointer',
                      border: recapDuration === d ? '1px solid var(--accent)' : '1px solid var(--border)',
                      background: recapDuration === d ? 'var(--accent-dim)' : 'transparent',
                    }}
                    onClick={() => setRecapDuration(d)}
                  >
                    {d}s
                  </button>
                ))}
              </div>
            </div>
            <div className="hint">
              Target duration for the generated YouTube Short (60–100s recommended).
            </div>
          </div>

          <div className="grid cols-2">
            <div className="field">
              <label htmlFor="recap-intro">Skip Intro / Opening (seconds)</label>
              <input
                id="recap-intro"
                type="number"
                min={0}
                max={600}
                step={5}
                value={introSkip}
                onChange={(e) => setIntroSkip(Math.max(0, Number(e.target.value) || 0))}
              />
              <div className="hint">Skip opening theme & credits from video sampling and story.</div>
            </div>
            <div className="field">
              <label htmlFor="recap-outro">Skip Outro / Credits (seconds)</label>
              <input
                id="recap-outro"
                type="number"
                min={0}
                max={600}
                step={5}
                value={outroSkip}
                onChange={(e) => setOutroSkip(Math.max(0, Number(e.target.value) || 0))}
              />
              <div className="hint">Skip ending credits & preview from video sampling and story.</div>
            </div>
          </div>
        </fieldset>
      )}

      <GenerateConfigFields
        form={form}
        onChange={setForm}
        options={options.data ?? null}
        showDuration={!isRecap && showDuration}
        durationHint={durationHint}
      />
      {error && (
        <p className="hint" style={{ color: 'var(--err)' }}>{error}</p>
      )}
      <div className="btn-row">
        <button
          onClick={() =>
            onConfirm(
              buildConfig(form, defaults, { skipDuration: isRecap || !showDuration }),
              isRecap ? { durationS: recapDuration, introSkipS: introSkip, outroSkipS: outroSkip } : undefined,
            )
          }
          disabled={busy || error != null}
          title={error ?? 'Start generation with these settings'}>
          {busy ? 'Starting…' : confirmLabel}
        </button>
        <button type="button" className="ghost" onClick={onClose} disabled={busy}>
          Cancel
        </button>
      </div>
    </dialog>
  );
}

/** Inline (non-modal) usage — the batches page controls its own submit. */
export function useGenerateConfigForm() {
  const options = useGenerationOptions();
  const defaults = options.data?.defaults ?? DEFAULT_FORM;
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [synced, setSynced] = useState(false);
  useEffect(() => {
    if (options.data && !synced) {
      setForm(options.data.defaults);
      setSynced(true);
    }
  }, [options.data, synced]);
  const error = validateForm(form);
  return {
    options: options.data ?? null,
    optionsLoading: options.loading,
    form,
    setForm,
    error,
    defaults,
    build: (opts?: { skipDuration?: boolean; skipScript?: boolean }) =>
      buildConfig(form, defaults, opts),
  };
}
