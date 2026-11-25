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

import { useCallback, useEffect, useMemo, useState } from 'react';

import { API_URL, api, useApi } from '@/lib/api';
import { WatermarkPositioner } from '@/components/watermark-positioner';
import { TimelineCut, TimelineSectionEditor } from '@/components/timeline-section-editor';

/* ── Shapes mirrored from the backend ──────────────────────────────────── */

export type BackgroundTemplateItem = {
  id: string;
  name: string;
  media_type: 'image' | 'video' | 'gif';
  filename: string;
  width: number;
  height: number;
  has_alpha: boolean;
  default_window: { x: number; y: number; w: number; h: number };
  file_size_bytes: number;
  created_at: string;
  file_url: string;
  thumbnail_url: string;
};

export type GenerationConfig = {
  min_duration_s?: number;
  max_duration_s?: number;
  intro_skip_s?: number;
  outro_skip_s?: number;
  timeline_cuts?: TimelineCut[];
  render_profile?: string;
  render_framing?: 'centered' | 'smart' | 'full_bleed' | 'presentation' | 'top_bottom' | 'blurred_background' | 'custom_template' | 'window_60';
  render_encoder?: 'cpu' | 'nvenc' | 'auto';
  captions_enabled?: boolean;
  narration_voice?: string;
  pronunciation_rules?: Record<string, string>;
  output_language?: string;
  speech_rate?: number;
  tone?: string;
  custom_instruction?: string;
  source_audio_volume?: number;
  narration_audio_volume?: number;
  ai_director_enabled?: boolean;
  bg_template_id?: string;
  bg_window_x?: number;
  bg_window_y?: number;
  bg_window_w?: number;
  bg_window_h?: number;
  watermark_enabled?: boolean;
  watermark_opacity?: number;
  watermark_x?: number;
  watermark_y?: number;
  watermark_w?: number;
  hook_headline?: string;
  hook_headline_duration_s?: number;
  hook_x?: number;
  hook_y?: number;
  caption_y?: number;
  series_badge?: string;
  series_badge_x?: number;
  series_badge_y?: number;
  production_style?: string;
  narration_preference?: 'any' | 'narrated' | 'original_audio';
  bgm_track?: string;
  bgm_volume?: number;
  anti_copyright_shield?: boolean;
  zoom_scale?: number;
  zoom_effect?: boolean;
  color_grade_enabled?: boolean;
  generate_hindi_companion?: boolean;
  bilingual_metadata?: boolean;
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
  supported_languages?: string[];
  quality?: string;
};

type ConfigOptions = {
  profiles: ProfileOption[];
  voices: VoiceOption[];
  /** Languages with at least one installed voice (always includes en). */
  languages?: { code: string; label: string }[];
  branding?: {
    logo_exists: boolean;
    logo_url: string;
    channel_title: string;
    default_opacity: number;
    default_x?: number;
    default_y?: number;
    default_w?: number;
  };
  defaults: Required<Omit<GenerationConfig, 'min_duration_s' | 'max_duration_s' | 'intro_skip_s' | 'outro_skip_s' | 'timeline_cuts'>> & {
    min_duration_s: number;
    max_duration_s: number;
    intro_skip_s: number;
    outro_skip_s: number;
    timeline_cuts?: TimelineCut[];
  };
};

/** High-value production styles offered in the creator configuration. */
export const PRODUCTION_STYLES: { id: string; label: string }[] = [
  { id: 'viral_hook', label: '🚀 Viral Hook (1.25x zoom, sticky top hook, seamless loop)' },
  { id: 'episode_recap', label: '📖 Episode Recap (Full story montage, muted source audio)' },
];

const STORY_TONES: { id: string; label: string; desc: string }[] = [
  { id: 'viral_hook', label: '🚀 Viral Hook', desc: 'Curiosity gap, contrarian shock, <2.5s hook headline' },
  { id: 'karma_downfall', label: '⚖️ Karma & Downfall', desc: '5-beat arc: Hubris → Forbidden cheat → Poetic downfall' },
  { id: 'suspense_mystery', label: '🕵️ Suspense & Mystery', desc: '5-beat arc: Hidden truth → Creeping clues → Shock reveal' },
  { id: 'anime_recap', label: '📖 Story Recap', desc: 'Fast-paced episode explainer with seamless plot progression' },
  { id: 'hinglish_funny', label: '🌶️ Hinglish Funny', desc: 'Natural Hindi+English comedy roast & high-energy commentary for Indian audiences' },
  { id: 'energetic', label: '⚡ High Energy', desc: 'Rapid punchlines and hype commentary' },
];

const FRAMING_LABELS: Record<string, string> = {
  centered: 'Centered (Fit 16:9, Blurred Background Fill)',
  window_60: '60% Window (Cropped 60% Height, Blurred Fill)',
  smart: 'Smart (Subject-Tracked Dynamic Reframing)',
  full_bleed: 'Full Bleed (9:16 Vertical Crop / Fill)',
  presentation: 'Presentation Card (Inset Video + Deep Blur)',
  top_bottom: 'Top & Bottom (Video on Top, Space Below)',
  custom_template: '🎨 Custom Frame Template (Image, GIF or Video)',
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
  min_duration_s: 30,
  max_duration_s: 60,
  intro_skip_s: 0,
  outro_skip_s: 0,
  timeline_cuts: [],
  render_profile: '',
  render_framing: 'centered',
  render_encoder: 'cpu',
  captions_enabled: false,
  narration_voice: '',
  pronunciation_rules: {},
  output_language: 'en',
  speech_rate: 1,
  tone: '',
  custom_instruction: '',
  source_audio_volume: 0.06,
  narration_audio_volume: 1,
  ai_director_enabled: true,
  bg_template_id: '',
  bg_window_x: 0,
  bg_window_y: 656,
  bg_window_w: 1080,
  bg_window_h: 608,
  watermark_enabled: true,
  watermark_opacity: 0.6,
  watermark_x: 12,
  watermark_y: 663,
  watermark_w: 140,
  hook_headline: '',
  hook_headline_duration_s: 0,
  hook_x: 540,
  hook_y: 154,
  caption_y: 1420,
  series_badge: '',
  series_badge_x: 65,
  series_badge_y: 154,
  production_style: '',
  narration_preference: 'narrated',
  bgm_track: '',
  bgm_volume: 0.12,
  anti_copyright_shield: true,
  zoom_scale: 1,
  zoom_effect: false,
  color_grade_enabled: false,
  generate_hindi_companion: true,
  bilingual_metadata: false,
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
    if (form.timeline_cuts && form.timeline_cuts.length > 0) {
      cfg.timeline_cuts = form.timeline_cuts;
    }
  }
  if (form.render_profile !== d.render_profile) cfg.render_profile = form.render_profile || undefined;
  if (form.render_framing === 'custom_template') {
    cfg.render_framing = 'custom_template';
    if (form.bg_template_id) cfg.bg_template_id = form.bg_template_id;
    if (form.bg_window_x !== undefined) cfg.bg_window_x = form.bg_window_x;
    if (form.bg_window_y !== undefined) cfg.bg_window_y = form.bg_window_y;
    if (form.bg_window_w !== undefined) cfg.bg_window_w = form.bg_window_w;
    if (form.bg_window_h !== undefined) cfg.bg_window_h = form.bg_window_h;
  } else if (form.render_framing !== d.render_framing) {
    cfg.render_framing = form.render_framing;
  }
  if (form.render_encoder !== d.render_encoder) cfg.render_encoder = form.render_encoder;
  if (form.captions_enabled !== d.captions_enabled) cfg.captions_enabled = form.captions_enabled;
  if (form.watermark_enabled) {
    cfg.watermark_enabled = true;
    cfg.watermark_opacity = form.watermark_opacity ?? 0.6;
    cfg.watermark_x = form.watermark_x ?? 12;
    cfg.watermark_y = form.watermark_y ?? 663;
    cfg.watermark_w = form.watermark_w ?? 140;
  } else {
    cfg.watermark_enabled = false;
  }
  // Send the selected default voice too, so per-short settings activate its provider.
  cfg.narration_voice = form.narration_voice || undefined;
  if (Object.keys(form.pronunciation_rules ?? {}).length)
    cfg.pronunciation_rules = form.pronunciation_rules;
  if (form.output_language !== d.output_language) cfg.output_language = form.output_language;
  // Always include output_language when explicitly set to non-English so the
  // backend knows to generate Hindi narration (not just rely on voice prefix).
  if (form.output_language && form.output_language !== 'en') cfg.output_language = form.output_language;
  cfg.speech_rate = form.speech_rate;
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
  if ((form.hook_headline || '').trim() !== (d.hook_headline || '').trim())
    cfg.hook_headline = form.hook_headline.trim() || undefined;
  if (form.hook_headline_duration_s && form.hook_headline_duration_s > 0)
    cfg.hook_headline_duration_s = form.hook_headline_duration_s;
  if (form.hook_x !== undefined && form.hook_x !== d.hook_x)
    cfg.hook_x = form.hook_x;
  if (form.hook_y !== undefined && form.hook_y !== d.hook_y)
    cfg.hook_y = form.hook_y;
  if (form.caption_y !== undefined && form.caption_y !== d.caption_y)
    cfg.caption_y = form.caption_y;
  if ((form.series_badge || '').trim() !== (d.series_badge || '').trim())
    cfg.series_badge = form.series_badge.trim() || undefined;
  if (form.series_badge_x !== undefined && form.series_badge_x !== d.series_badge_x)
    cfg.series_badge_x = form.series_badge_x;
  if (form.series_badge_y !== undefined && form.series_badge_y !== d.series_badge_y)
    cfg.series_badge_y = form.series_badge_y;
  if (form.production_style !== d.production_style)
    cfg.production_style = form.production_style || undefined;
  if (form.narration_preference !== d.narration_preference)
    cfg.narration_preference = form.narration_preference;
  cfg.bgm_track = form.bgm_track || 'auto';
  if (form.bgm_volume !== d.bgm_volume)
    cfg.bgm_volume = form.bgm_volume;
  if (form.anti_copyright_shield !== d.anti_copyright_shield)
    cfg.anti_copyright_shield = form.anti_copyright_shield;
  if (form.zoom_scale !== d.zoom_scale)
    cfg.zoom_scale = form.zoom_scale;
  if (form.zoom_effect !== d.zoom_effect)
    cfg.zoom_effect = form.zoom_effect;
  if (form.color_grade_enabled !== d.color_grade_enabled)
    cfg.color_grade_enabled = form.color_grade_enabled;
  // Hindi companion and bilingual metadata are always enabled (companion is skipped
  // only when the primary output language is already Hindi).
  cfg.generate_hindi_companion = !form.output_language?.startsWith('hi');
  cfg.bilingual_metadata = true;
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
  const match = voices.filter((v) => (v.language ?? '') === lang
    || (v.supported_languages ?? []).includes(lang));
  if (match.length === 0) return '';
  match.sort((a, b) =>
    (b.is_default ? 1 : 0) - (a.is_default ? 1 : 0)
    || (QUALITY_RANK[a.quality ?? ''] ?? 3) - (QUALITY_RANK[b.quality ?? ''] ?? 3)
    || a.id.localeCompare(b.id));
  return match[0].id;
}

export function FramingPreview({
  framing = 'centered',
  windowX = 0,
  windowY = 656,
  windowW = 1080,
  windowH = 608,
  templateThumbnail,
}: {
  framing?: string;
  windowX?: number;
  windowY?: number;
  windowW?: number;
  windowH?: number;
  templateThumbnail?: string;
}) {
  const isCentered = framing === 'centered' || framing === 'blurred_background';
  const isWindow60 = framing === 'window_60';
  const isSmart = framing === 'smart';
  const isFullBleed = framing === 'full_bleed';
  const isPresentation = framing === 'presentation' || framing === 'card';
  const isTopBottom = framing === 'top_bottom';
  const isCustomTemplate = framing === 'custom_template';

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
            : isCustomTemplate
            ? 'linear-gradient(180deg, #181826 0%, #090a10 100%)'
            : 'radial-gradient(circle, #312e81 0%, #0f172a 100%)',
          filter: isFullBleed || isCustomTemplate ? 'none' : 'blur(3px)',
          opacity: isFullBleed ? 0.3 : 0.85,
        }}
      />

      {/* Blur pattern stripes */}
      {!isFullBleed && !isCustomTemplate && (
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
          zIndex: 4,
          background: 'rgba(0,0,0,0.75)',
          borderRadius: 3,
          padding: '1px 2px',
        }}
      >
        {isFullBleed ? '9:16 Full Bleed' : isWindow60 ? '60% Cropped Window' : isTopBottom ? 'Blurred Bottom' : isPresentation ? 'Blurred Canvas' : isCustomTemplate ? 'Custom Template' : 'Blurred Fill'}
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

      {isCustomTemplate && (
        <>
          {templateThumbnail ? (
            <img
              src={templateThumbnail}
              alt="Template Background"
              style={{
                position: 'absolute',
                inset: 0,
                width: '100%',
                height: '100%',
                objectFit: 'cover',
                zIndex: 1,
                opacity: 0.8,
              }}
              onError={(e) => {
                (e.target as HTMLElement).style.display = 'none';
              }}
            />
          ) : (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                backgroundImage: 'repeating-linear-gradient(45deg, rgba(99,102,241,0.08) 0, rgba(99,102,241,0.08) 6px, transparent 6px, transparent 12px)',
                zIndex: 1,
              }}
            />
          )}
          {/* Scaled cutout window */}
          <div
            style={{
              position: 'absolute',
              left: `${Math.round((windowX / 1080) * 110)}px`,
              top: `${Math.round((windowY / 1920) * 195)}px`,
              width: `${Math.max(20, Math.round((windowW / 1080) * 110))}px`,
              height: `${Math.max(16, Math.round((windowH / 1920) * 195))}px`,
              background: 'linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%)',
              border: '1.5px solid #38bdf8',
              borderRadius: 3,
              boxShadow: '0 2px 8px rgba(0,0,0,0.7)',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              zIndex: 3,
              overflow: 'hidden',
            }}
          >
            <span style={{ fontSize: 7, fontWeight: 800, color: '#ffffff', textShadow: '0 1px 2px #000' }}>
              Episode Window
            </span>
            <span style={{ fontSize: 6, color: 'rgba(255,255,255,0.9)' }}>
              {windowW}×{windowH}
            </span>
          </div>
        </>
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

      {isWindow60 && (
        <div
          style={{
            position: 'relative',
            width: '100%',
            height: 117, // 60% of 195 height
            background: 'linear-gradient(135deg, #0284c7 0%, #2563eb 100%)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 3,
            boxShadow: '0 2px 10px rgba(0,0,0,0.6)',
            borderTop: '1.5px solid rgba(255,255,255,0.4)',
            borderBottom: '1.5px solid rgba(255,255,255,0.4)',
          }}
        >
          <span style={{ fontSize: 8.5, fontWeight: 800, color: '#ffffff', textShadow: '0 1px 2px #000' }}>
            60% Video Window
          </span>
          <span style={{ fontSize: 7, color: 'rgba(255,255,255,0.9)' }}>
            Cropped & Centered
          </span>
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

export function CustomTemplateManager({
  selectedId,
  onSelect,
  windowX,
  windowY,
  windowW,
  windowH,
  onWindowChange,
}: {
  selectedId?: string;
  onSelect: (tmpl: BackgroundTemplateItem) => void;
  windowX: number;
  windowY: number;
  windowW: number;
  windowH: number;
  onWindowChange: (coords: { x: number; y: number; w: number; h: number }) => void;
}) {
  const [templates, setTemplates] = useState<BackgroundTemplateItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [customName, setCustomName] = useState('');
  const [showSliders, setShowSliders] = useState(true);

  const fetchTemplates = useCallback(async () => {
    try {
      setLoading(true);
      const res = await api<{ templates: BackgroundTemplateItem[] }>('/templates');
      setTemplates(res.templates || []);
    } catch {
      // quiet fail or keep current
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchTemplates();
  }, [fetchTemplates]);

  useEffect(() => {
    if (!selectedId && templates.length > 0) {
      onSelect(templates[0]);
    }
  }, [selectedId, templates, onSelect]);

  const handleUpload = async (file: File) => {
    try {
      setUploading(true);
      setUploadError(null);
      const formData = new FormData();
      formData.append('file', file);
      if (customName.trim()) {
        formData.append('name', customName.trim());
      }
      const res = await fetch(`${API_URL}/templates/upload`, {
        method: 'POST',
        body: formData,
      });
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || 'Upload failed');
      }
      const data: BackgroundTemplateItem = await res.json();
      setCustomName('');
      await fetchTemplates();
      onSelect(data);
    } catch (e: any) {
      setUploadError(e.message || String(e));
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (tmpl: BackgroundTemplateItem, e: React.MouseEvent) => {
    e.stopPropagation();
    if (!confirm(`Delete framing template "${tmpl.name}"?`)) return;
    try {
      await api(`/templates/${tmpl.id}`, { method: 'DELETE' });
      await fetchTemplates();
    } catch (err: any) {
      alert(`Could not delete template: ${err.message || String(err)}`);
    }
  };

  return (
    <div
      style={{
        marginTop: 12,
        padding: 14,
        background: 'rgba(255, 255, 255, 0.03)',
        border: '1px solid var(--border, #333)',
        borderRadius: 8,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
        <div>
          <div style={{ fontWeight: 700, fontSize: 13, color: '#f8fafc' }}>
            🎨 Background Framing Templates
          </div>
          <div style={{ fontSize: 11, color: 'var(--muted, #94a3b8)', marginTop: 2 }}>
            Upload custom image, animated GIF, or looping video with an episode window cutout.
          </div>
        </div>
        <button
          type="button"
          className="ghost"
          style={{ fontSize: 11, padding: '3px 8px' }}
          onClick={fetchTemplates}
        >
          🔄 Refresh
        </button>
      </div>

      {/* Templates List */}
      {loading ? (
        <div style={{ fontSize: 12, color: 'var(--muted, #999)', padding: '12px 0' }}>
          Loading uploaded templates...
        </div>
      ) : templates.length === 0 ? (
        <div
          style={{
            padding: '16px',
            textAlign: 'center',
            fontSize: 12,
            color: 'var(--muted, #94a3b8)',
            border: '1px dashed var(--border, #444)',
            borderRadius: 6,
            marginBottom: 12,
          }}
        >
          No background framing templates uploaded yet. Upload your first image or video template below!
        </div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(130px, 1fr))',
            gap: 10,
            marginBottom: 14,
            maxHeight: 220,
            overflowY: 'auto',
          }}
        >
          {templates.map((tmpl) => {
            const isSelected = tmpl.id === selectedId;
            return (
              <div
                key={tmpl.id}
                onClick={() => onSelect(tmpl)}
                style={{
                  position: 'relative',
                  border: isSelected ? '2px solid var(--accent, #6366f1)' : '1px solid var(--border, #333)',
                  borderRadius: 6,
                  background: isSelected ? 'rgba(99, 102, 241, 0.1)' : 'rgba(0,0,0,0.2)',
                  padding: 6,
                  cursor: 'pointer',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                  boxShadow: isSelected ? '0 0 10px rgba(99, 102, 241, 0.3)' : 'none',
                }}
              >
                <div
                  style={{
                    width: '100%',
                    height: 90,
                    background: '#090d16',
                    borderRadius: 4,
                    overflow: 'hidden',
                    position: 'relative',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                  }}
                >
                  <img
                    src={`${API_URL}${tmpl.thumbnail_url}`}
                    alt={tmpl.name}
                    style={{ width: '100%', height: '100%', objectFit: 'contain' }}
                    onError={(e) => {
                      (e.target as HTMLElement).style.display = 'none';
                    }}
                  />
                  {tmpl.has_alpha && (
                    <span
                      style={{
                        position: 'absolute',
                        bottom: 3,
                        left: 3,
                        fontSize: 8.5,
                        background: 'rgba(16, 185, 129, 0.85)',
                        color: '#fff',
                        padding: '1px 3px',
                        borderRadius: 2,
                        fontWeight: 700,
                      }}
                    >
                      Alpha PNG
                    </span>
                  )}
                  <span
                    style={{
                      position: 'absolute',
                      top: 3,
                      right: 3,
                      fontSize: 8,
                      background: 'rgba(0,0,0,0.7)',
                      color: '#cbd5e1',
                      padding: '1px 3px',
                      borderRadius: 2,
                      textTransform: 'uppercase',
                    }}
                  >
                    {tmpl.media_type}
                  </span>
                </div>
                <div
                  style={{
                    fontSize: 11,
                    fontWeight: isSelected ? 700 : 500,
                    color: isSelected ? '#ffffff' : '#cbd5e1',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={tmpl.name}
                >
                  {tmpl.name}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 9, color: 'var(--muted, #64748b)' }}>
                    {tmpl.width}×{tmpl.height}
                  </span>
                  <button
                    type="button"
                    onClick={(e) => handleDelete(tmpl, e)}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      color: 'var(--err, #ef4444)',
                      fontSize: 10,
                      cursor: 'pointer',
                      padding: '0 2px',
                    }}
                    title="Delete template"
                  >
                    🗑️
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Upload Zone */}
      <div
        style={{
          border: '1px dashed var(--border, #444)',
          borderRadius: 6,
          padding: 10,
          background: 'rgba(0,0,0,0.15)',
          marginBottom: 14,
        }}
      >
        <div style={{ fontSize: 12, fontWeight: 600, color: '#f1f5f9', marginBottom: 6 }}>
          ➕ Upload New Frame Template
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input
            type="text"
            placeholder="Template name (optional)"
            value={customName}
            onChange={(e) => setCustomName(e.target.value)}
            style={{ flex: 1, minWidth: 150, fontSize: 12, padding: '5px 8px' }}
          />
          <label
            className="chip ghost"
            style={{
              cursor: uploading ? 'wait' : 'pointer',
              fontSize: 11,
              padding: '6px 12px',
              border: '1px solid var(--accent, #6366f1)',
              background: 'var(--accent-dim, rgba(99, 102, 241, 0.15))',
              color: '#f8fafc',
            }}
          >
            {uploading ? '⏳ Uploading & Probing...' : '📁 Select File (.png, .gif, .mp4)'}
            <input
              type="file"
              accept=".png,.jpg,.jpeg,.webp,.gif,.mp4,.webm"
              style={{ display: 'none' }}
              disabled={uploading}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) handleUpload(file);
              }}
            />
          </label>
        </div>
        {uploadError && (
          <div style={{ color: 'var(--err, #ef4444)', fontSize: 11, marginTop: 4 }}>
            ⚠️ {uploadError}
          </div>
        )}
        <div style={{ fontSize: 10.5, color: 'var(--muted, #94a3b8)', marginTop: 4 }}>
          Recommended: 1080×1920 portrait PNG (transparent cutout in middle), looping GIF, or 9:16 background MP4.
        </div>
      </div>

      {/* Window Placement Sliders */}
      <div style={{ borderTop: '1px solid var(--border, #333)', paddingTop: 10 }}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            cursor: 'pointer',
          }}
          onClick={() => setShowSliders(!showSliders)}
        >
          <div style={{ fontSize: 12, fontWeight: 700, color: '#f8fafc' }}>
            🪟 Episode Cutout Window Placement ({windowW}×{windowH} at {windowX},{windowY})
          </div>
          <span style={{ fontSize: 11, color: 'var(--muted, #94a3b8)' }}>
            {showSliders ? '▲ Collapse' : '▼ Expand'}
          </span>
        </div>

        {showSliders && (
          <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
            {/* Quick presets */}
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
              <span style={{ fontSize: 11, color: 'var(--muted, #94a3b8)' }}>Quick presets:</span>
              <button
                type="button"
                className="chip ghost"
                style={{ fontSize: 10, padding: '2px 6px' }}
                onClick={() => onWindowChange({ x: 0, y: 656, w: 1080, h: 608 })}
              >
                Centered 16:9 (Default)
              </button>
              <button
                type="button"
                className="chip ghost"
                style={{ fontSize: 10, padding: '2px 6px' }}
                onClick={() => onWindowChange({ x: 0, y: 100, w: 1080, h: 608 })}
              >
                Top Half
              </button>
              <button
                type="button"
                className="chip ghost"
                style={{ fontSize: 10, padding: '2px 6px' }}
                onClick={() => onWindowChange({ x: 0, y: 1200, w: 1080, h: 608 })}
              >
                Bottom Half
              </button>
              <button
                type="button"
                className="chip ghost"
                style={{ fontSize: 10, padding: '2px 6px' }}
                onClick={() => onWindowChange({ x: 0, y: 420, w: 1080, h: 1080 })}
              >
                Square Center
              </button>
            </div>

            <div className="grid cols-2" style={{ gap: 8, marginTop: 4 }}>
              <div>
                <label style={{ fontSize: 11, color: '#cbd5e1' }}>
                  Cutout Y (Vertical position: {windowY}px)
                </label>
                <input
                  type="range"
                  min={0}
                  max={Math.max(0, 1920 - windowH)}
                  step={2}
                  value={windowY}
                  onChange={(e) => onWindowChange({ x: windowX, y: Number(e.target.value), w: windowW, h: windowH })}
                />
              </div>
              <div>
                <label style={{ fontSize: 11, color: '#cbd5e1' }}>
                  Cutout X (Horizontal position: {windowX}px)
                </label>
                <input
                  type="range"
                  min={0}
                  max={Math.max(0, 1080 - windowW)}
                  step={2}
                  value={windowX}
                  onChange={(e) => onWindowChange({ x: Number(e.target.value), y: windowY, w: windowW, h: windowH })}
                />
              </div>
              <div>
                <label style={{ fontSize: 11, color: '#cbd5e1' }}>
                  Cutout Width ({windowW}px)
                </label>
                <input
                  type="range"
                  min={100}
                  max={1080}
                  step={2}
                  value={windowW}
                  onChange={(e) => onWindowChange({ x: windowX, y: windowY, w: Number(e.target.value), h: windowH })}
                />
              </div>
              <div>
                <label style={{ fontSize: 11, color: '#cbd5e1' }}>
                  Cutout Height ({windowH}px)
                </label>
                <input
                  type="range"
                  min={100}
                  max={1920}
                  step={2}
                  value={windowH}
                  onChange={(e) => onWindowChange({ x: windowX, y: windowY, w: windowW, h: Number(e.target.value) })}
                />
              </div>
            </div>
          </div>
        )}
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
  /** When false, production style preset selector is omitted (e.g. when selected at the top level). */
  showProductionStyle?: boolean;
  /** When false, the Hook Headline and Series Badge inputs are omitted (e.g. during pre-transcription configure step). */
  showViralRetention?: boolean;
  /** When false, framing, canvas and watermark positioner are omitted. */
  showFraming?: boolean;
  framingLegend?: string;
  showGenerationOptions?: boolean;
  /** When false, narration language, voice and speed are omitted. */
  showNarration?: boolean;
  /** When false, the tone/archetype selector is omitted (e.g. when determined by style preset). */
  showTone?: boolean;
  /** When false, audio volume mixing, BGM and mode toggles are omitted. */
  showAudio?: boolean;
  /** When false, the "Original Voice" toggle is hidden (e.g. for Episode Story Recap). */
  allowOriginalVoice?: boolean;
  /** When false, the anti-copyright shield checkbox is omitted. */
  showShield?: boolean;
  sourceId?: string | null;
  sourceDurationS?: number | null;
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
  showProductionStyle = true,
  showViralRetention = true,
  showFraming = true,
  framingLegend = 'Video style & Framing',
  showGenerationOptions = true,
  showNarration = true,
  showTone = true,
  showAudio = true,
  allowOriginalVoice = true,
  showShield = true,
  sourceId,
  sourceDurationS,
}: PanelProps) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [savingDefault, setSavingDefault] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [uploadedMusic, setUploadedMusic] = useState<Array<{ id: string; title: string }>>([]);
  const [verifiedMusic, setVerifiedMusic] = useState<Array<{ id: string; title: string; verified: boolean }>>([]);
  const [musicError, setMusicError] = useState('');
  const [musicMood, setMusicMood] = useState('suspense');
  const [pronunciationName, setPronunciationName] = useState('');
  const [pronunciationSpoken, setPronunciationSpoken] = useState('');
  const [voiceText, setVoiceText] = useState('');
  const [voicePreview, setVoicePreview] = useState('');
  const [voicePreviewError, setVoicePreviewError] = useState('');
  const [voicePreviewLoading, setVoicePreviewLoading] = useState(false);
  useEffect(() => () => { if (voicePreview) URL.revokeObjectURL(voicePreview); }, [voicePreview]);

  useEffect(() => {
    if (!showAudio) return;
    void api<{ custom: Array<{ id: string; title: string }>; curated: Array<{ id: string; title: string; verified: boolean }> }>('/music/catalog')
      .then((data) => { setUploadedMusic(data.custom); setVerifiedMusic(data.curated.filter((track) => track.verified)); })
      .catch(() => setMusicError('Could not load uploaded music.'));
  }, [showAudio]);

  const handleSaveDefault = async () => {
    try {
      setSavingDefault(true);
      await api('/branding/logo/position', {
        method: 'POST',
        json: {
          x: form.watermark_x ?? 12,
          y: form.watermark_y ?? 663,
          w: form.watermark_w ?? 140,
          opacity: form.watermark_opacity ?? 0.6,
        },
      });
      setSaveSuccess(true);
      setTimeout(() => setSaveSuccess(false), 2500);
    } catch {
      // ignore
    } finally {
      setSavingDefault(false);
    }
  };

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    onChange({ ...form, [key]: value });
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
          <div style={{ marginTop: 12 }}>
            <TimelineSectionEditor
              cuts={form.timeline_cuts || []}
              onChange={(newCuts) => {
                const startCut = newCuts.find((c) => c.start_s <= 0.001);
                onChange({
                  ...form,
                  timeline_cuts: newCuts,
                  intro_skip_s: startCut ? startCut.end_s : 0,
                });
              }}
              sourceId={sourceId}
              sourceDurationS={sourceDurationS}
            />
          </div>
          {form.min_duration_s >= form.max_duration_s && (
            <div className="hint" style={{ color: 'var(--err)' }}>
              Min must be less than max.
            </div>
          )}
          {durationHint && <div className="hint">{durationHint}</div>}
        </fieldset>
      )}

      {showFraming && (
        <fieldset className="gen-config-group">
          <legend>{framingLegend}</legend>
          {showProductionStyle && (
            <div className="field">
              <label htmlFor="gc-profile">Production Style (Pacing, Zooms & Audio Dynamics)</label>
              <select id="gc-profile" value={form.render_profile}
                onChange={(e) => set('render_profile', e.target.value)}>
                <option value="">Custom / Default Style (Configured by framing & audio below)</option>
                {PRODUCTION_STYLES.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </select>
              <div className="hint">
                Production styles automatically configure camera zoom punch-ins, audio ducking ratios, and pacing. Framing and captions can still be tailored below.
              </div>
            </div>
          )}
          <div className="field">
            <label htmlFor="gc-captions">
              <input id="gc-captions" type="checkbox"
                checked={form.captions_enabled}
                onChange={(e) => set('captions_enabled', e.target.checked)} />
              {' '}Burn word captions{form.render_profile ? ' (overrides the style)' : ''}
            </label>
          </div>

          {/* Unified Framing & Layout Strategy with Live 9:16 Canvas, Framing Backdrop & Draggable/Zoomable Logo */}
          <div className="field" style={{ marginTop: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <label htmlFor="gc-framing" style={{ margin: 0, fontWeight: 700, fontSize: 13 }}>
                Framing & Layout Strategy
              </label>
              {options?.branding?.logo_exists ? (
                <span
                  style={{
                    fontSize: 11,
                    padding: '2px 8px',
                    borderRadius: 4,
                    background: 'rgba(34, 197, 94, 0.15)',
                    color: '#22c55e',
                    border: '1px solid rgba(34, 197, 94, 0.3)',
                    fontWeight: 500,
                  }}
                >
                  ✓ {options?.branding?.channel_title || 'Harsh Gaming'} Logo
                </span>
              ) : null}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 4 }}>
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
                    {k === 'centered'
                      ? 'Centered Blur'
                      : k === 'window_60'
                      ? '🖼️ 60% Window'
                      : k === 'smart'
                      ? 'Smart Reframe'
                      : k === 'full_bleed'
                      ? 'Full Bleed'
                      : k === 'presentation'
                      ? 'Card Inset'
                      : k === 'custom_template'
                      ? '🎨 Custom Frame'
                      : 'Top & Bottom'}
                  </button>
                ))}
              </div>
              <div className="hint" style={{ marginTop: 2 }}>
                {form.render_framing === 'centered' && 'Original 16:9 widescreen video centered with gaussian-blurred background fill (same layout as episode recap).'}
                {form.render_framing === 'window_60' && 'Video covers 60% of canvas height (1152px cropped to fill), with blurred background fill in top and bottom safe zones.'}
                {form.render_framing === 'smart' && 'AI/Vision subject-tracking dynamic framing.'}
                {form.render_framing === 'full_bleed' && '9:16 full-bleed crop filling the entire canvas without letterboxing.'}
                {form.render_framing === 'presentation' && 'Presentation card layout with 94% width inset video and deep background blur.'}
                {form.render_framing === 'top_bottom' && 'Video pinned to top half of canvas with caption space below on blurred backdrop.'}
                {form.render_framing === 'custom_template' && 'Custom background framing template (PNG cutout, GIF, or looping MP4) with designated episode window cutout.'}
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

            {/* Interactive 9:16 Framing Canvas with Draggable & Zoomable Logo Watermark */}
            <div style={{ marginTop: 14 }}>
              <WatermarkPositioner
                logoUrl={
                  options?.branding?.logo_url
                    ? `${API_URL}${options.branding.logo_url}`
                    : `${API_URL}/branding/logo/file`
                }
                channelName={options?.branding?.channel_title || 'Harsh Gaming'}
                coords={{
                  x: form.watermark_x ?? 12,
                  y: form.watermark_y ?? 663,
                  w: form.watermark_w ?? 140,
                  opacity: form.watermark_opacity ?? 0.6,
                }}
                onChange={(coords) => {
                  onChange({
                    ...form,
                    watermark_x: coords.x,
                    watermark_y: coords.y,
                    watermark_w: coords.w,
                    watermark_opacity: coords.opacity,
                  });
                }}
                framing={form.render_framing}
                windowX={form.bg_window_x ?? 0}
                windowY={form.bg_window_y ?? 656}
                windowW={form.bg_window_w ?? 1080}
                windowH={form.bg_window_h ?? 608}
                templateThumbnail={form.bg_template_id ? `${API_URL}/templates/${form.bg_template_id}/thumbnail` : undefined}
                enabled={form.watermark_enabled}
                onToggleEnabled={(enabled) => set('watermark_enabled', enabled)}
                onDeleteLogo={() => set('watermark_enabled', false)}
                onSaveDefault={handleSaveDefault}
                savingDefault={savingDefault}
                saveSuccess={saveSuccess}
                hookHeadline={showViralRetention ? form.hook_headline : undefined}
                seriesBadge={showViralRetention ? form.series_badge : undefined}
                hookX={form.hook_x ?? 540}
                hookY={form.hook_y ?? 154}
                onHookPosChange={(x, y) => {
                  onChange({ ...form, hook_x: x, hook_y: y });
                }}
                onHookYChange={(y) => set('hook_y', y)}
                onDeleteHookHeadline={() => set('hook_headline', '')}
                onAddHookHeadline={() => set('hook_headline', 'VIRAL MOMENT')}
                seriesBadgeX={form.series_badge_x ?? 65}
                seriesBadgeY={form.series_badge_y ?? 154}
                onSeriesBadgePosChange={(x, y) => {
                  onChange({ ...form, series_badge_x: x, series_badge_y: y });
                }}
                onDeleteSeriesBadge={() => set('series_badge', '')}
                onAddSeriesBadge={() => set('series_badge', 'PART 1')}
                captionY={form.caption_y ?? 1420}
                onCaptionYChange={(y) => set('caption_y', y)}
                captionEnabled={form.captions_enabled ?? true}
                onToggleCaptionEnabled={(enabled) => set('captions_enabled', enabled)}
                onDeleteCaption={() => set('captions_enabled', false)}
              />
            </div>
          </div>

          {form.render_framing === 'custom_template' && (
            <CustomTemplateManager
              selectedId={form.bg_template_id}
              onSelect={(tmpl) => {
                onChange({
                  ...form,
                  bg_template_id: tmpl.id,
                  bg_window_x: tmpl.default_window.x,
                  bg_window_y: tmpl.default_window.y,
                  bg_window_w: tmpl.default_window.w,
                  bg_window_h: tmpl.default_window.h,
                });
              }}
              windowX={form.bg_window_x ?? 0}
              windowY={form.bg_window_y ?? 656}
              windowW={form.bg_window_w ?? 1080}
              windowH={form.bg_window_h ?? 608}
              onWindowChange={(coords) => {
                onChange({
                  ...form,
                  bg_window_x: coords.x,
                  bg_window_y: coords.y,
                  bg_window_w: coords.w,
                  bg_window_h: coords.h,
                });
              }}
            />
          )}
        </fieldset>
      )}

      {showViralRetention && (
        <fieldset className="gen-config-group">
          <legend>🔥 Viral Retention & Top Hook Banner</legend>
          <div className="field">
            <label htmlFor="gc-hook-headline" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>Top Hook Headline (Sticky Yellow Banner)</span>
              <span style={{ fontSize: 11, color: '#f59e0b', fontWeight: 600 }}>Algorithm Retention Driver ⚡</span>
            </label>
            <div className="btn-row" style={{ margin: '4px 0 8px', gap: 6, flexWrap: 'wrap' }}>
              {[
                'WAIT FOR THE END 💀',
                'WHAT HE SAID AT 0:20 😱',
                'THE MOST UNHINGED MOMENT 🚀',
                'HE ACTUALLY SAID THIS?! 🤯',
                'WATCH HIS REACTION 👀',
              ].map((p) => {
                const isSelected = form.hook_headline === p;
                return (
                  <button
                    key={p}
                    type="button"
                    className={`btn btn-sm ${isSelected ? 'btn-primary' : 'btn-subtle'}`}
                    style={{ fontSize: '0.78rem', padding: '3px 8px' }}
                    onClick={() => set('hook_headline', isSelected ? '' : p)}
                  >
                    {p}
                  </button>
                );
              })}
            </div>
            <input
              id="gc-hook-headline"
              type="text"
              value={form.hook_headline}
              onChange={(e) => set('hook_headline', e.target.value)}
              placeholder="e.g. RICK ASKS MORTY TO DO WHAT?! 💀 (or click a viral preset above)"
            />
            <div className="hint">
              Burns a high-contrast yellow hook banner with black outline in the top safe zone to stop users from swiping in the first 2 seconds.
            </div>
          </div>

          <div className="grid cols-2" style={{ marginTop: 8 }}>
            <div className="field">
              <label htmlFor="gc-series-badge">Series / Episode Badge</label>
              <div className="btn-row" style={{ margin: '4px 0 6px', gap: 4, flexWrap: 'wrap' }}>
                {['PART 1', 'PART 2', 'EP 01', 'EP 02'].map((b) => (
                  <button
                    key={b}
                    type="button"
                    className={`btn btn-sm ${form.series_badge === b ? 'btn-primary' : 'btn-subtle'}`}
                    style={{ fontSize: '0.75rem', padding: '2px 8px' }}
                    onClick={() => set('series_badge', form.series_badge === b ? '' : b)}
                  >
                    {b}
                  </button>
                ))}
              </div>
              <input
                id="gc-series-badge"
                type="text"
                value={form.series_badge}
                onChange={(e) => set('series_badge', e.target.value)}
                placeholder="e.g. PART 1, EP 05"
              />
              <div className="hint">
                Displays a neat episodic badge in the top corner to encourage binge-watching across your channel.
              </div>
            </div>

            <div className="field">
              <label htmlFor="gc-hook-dur">Banner Display Duration</label>
              <select
                id="gc-hook-dur"
                value={form.hook_headline_duration_s || 0}
                onChange={(e) => set('hook_headline_duration_s', Number(e.target.value))}
              >
                <option value={0}>Full Short (Persistent — Recommended for Shorts)</option>
                <option value={3.5}>First 3.5 seconds (Hook Only)</option>
                <option value={5}>First 5.0 seconds</option>
                <option value={8}>First 8.0 seconds</option>
              </select>
              <div className="hint">
                Persistent banners keep new viewers contextualized if they scroll in mid-way.
              </div>
            </div>
          </div>
        </fieldset>
      )}

      {showNarration && (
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
                  const next = { ...form, output_language: lang };
                  // Pair the voice with the language only when the current
                  // voice does not already fit it (explicit choices survive).
                  if (current?.language !== lang
                    && !(current?.supported_languages ?? []).includes(lang)) {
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
                    {v.label}{(v.supported_languages?.join('/') || v.language)
                      ? ` · ${v.supported_languages?.join('/') || v.language}` : ''}
                    {v.is_default ? ' (default)' : ''}
                  </option>
                ))}
              </select>
              {!voices.some((v) => (v.language ?? '') === form.output_language
                || (v.supported_languages ?? []).includes(form.output_language))
                && form.output_language !== 'en' && (
                <div className="hint">
                  No installed voice for this language yet — the server default
                  voice will be used. Add a voice for it under
                  runtime/piper-voices or on the AI and Models page.
                </div>
              )}
            </div>
          </div>
          <div className="field">
            <label htmlFor="gc-pronunciation-name">Name pronunciation for this Short</label>
            <div className="btn-row">
              <input id="gc-pronunciation-name" placeholder="Written name" maxLength={80}
                value={pronunciationName} onChange={(event) => setPronunciationName(event.target.value)} />
              <input aria-label="Spoken spelling" placeholder="Spoken spelling" maxLength={80}
                value={pronunciationSpoken} onChange={(event) => setPronunciationSpoken(event.target.value)} />
              <button type="button" disabled={!pronunciationName.trim() || !pronunciationSpoken.trim()
                || Object.keys(form.pronunciation_rules ?? {}).length >= 20}
                onClick={() => {
                  const name = pronunciationName.trim();
                  const next = { ...(form.pronunciation_rules ?? {}) };
                  for (const existing of Object.keys(next)) {
                    if (existing.toLocaleLowerCase() === name.toLocaleLowerCase()) delete next[existing];
                  }
                  set('pronunciation_rules', { ...next, [name]: pronunciationSpoken.trim() });
                  setPronunciationName(''); setPronunciationSpoken('');
                }}>Add</button>
            </div>
            {Object.entries(form.pronunciation_rules ?? {}).map(([name, spoken]) => (
              <div key={name}>{name} → {spoken}{' '}
                <button type="button" onClick={() => {
                  const next = { ...form.pronunciation_rules }; delete next[name];
                  set('pronunciation_rules', next);
                }}>Remove</button>
              </div>
            ))}
            <div className="hint">Only generated speech changes; the script and captions keep the written name.</div>
          </div>
          <div className="field">
            <label htmlFor="gc-voice-preview-text">Preview voice and names</label>
            <textarea id="gc-voice-preview-text" maxLength={300} value={voiceText}
              onChange={(event) => setVoiceText(event.target.value)}
              placeholder="Type a short sentence to hear it in the selected voice" />
            <button type="button" disabled={!voiceText.trim() || voicePreviewLoading}
              onClick={async () => {
                setVoicePreviewError(''); setVoicePreviewLoading(true);
                try {
                  const response = await fetch(`${API_URL}/render/voices/preview`, {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ text: voiceText, voice_id: form.narration_voice || null,
                      language: form.output_language, speech_rate: form.speech_rate,
                      pronunciation_rules: form.pronunciation_rules ?? {} }),
                  });
                  if (!response.ok) {
                    const error = await response.json().catch(() => ({}));
                    throw new Error(typeof error.detail === 'string' ? error.detail : 'Voice preview failed.');
                  }
                  setVoicePreview(URL.createObjectURL(await response.blob()));
                } catch (error) {
                  setVoicePreviewError(error instanceof Error ? error.message : 'Voice preview failed.');
                } finally { setVoicePreviewLoading(false); }
              }}>{voicePreviewLoading ? 'Preparing…' : 'Preview voice'}</button>
            {voicePreviewError && <p role="alert">{voicePreviewError}</p>}
            {voicePreview && <audio controls src={voicePreview}>Voice preview</audio>}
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
              {showTone && (
                <div className="field">
                  <label htmlFor="gc-tone">Story Archetype / Tone (Retention Driver)</label>
                  <div className="btn-row" style={{ margin: '6px 0 8px', gap: 6, flexWrap: 'wrap' }}>
                    {STORY_TONES.map((t) => {
                      const isSelected = form.tone === t.id;
                      return (
                        <button
                          key={t.id}
                          type="button"
                          className={`btn btn-sm ${isSelected ? 'btn-primary' : 'btn-subtle'}`}
                          style={{ fontSize: '0.8rem', padding: '4px 10px' }}
                          onClick={() => set('tone', isSelected ? '' : t.id)}
                          title={t.desc}
                        >
                          {t.label}
                        </button>
                      );
                    })}
                  </div>
                  <input id="gc-tone" type="text" value={form.tone}
                    onChange={(e) => set('tone', e.target.value)}
                    placeholder="Custom tone or select preset chip above (e.g. karma_downfall, suspense_mystery)" />
                  {form.tone && STORY_TONES.find((t) => t.id === form.tone) && (
                    <div className="hint" style={{ color: 'var(--accent, #0066cc)', marginTop: 4 }}>
                      💡 {STORY_TONES.find((t) => t.id === form.tone)?.desc}
                    </div>
                  )}
                </div>
              )}
              <div className="field">
                <label htmlFor="gc-instruction">Custom instruction (optional)</label>
                <textarea id="gc-instruction" rows={2} value={form.custom_instruction}
                  onChange={(e) => set('custom_instruction', e.target.value)}
                  placeholder="Extra narration guidance" />
              </div>
            </>
          )}
        </fieldset>
      )}

      {showAudio && (
        <fieldset className="gen-config-group">
          <legend>Audio & Voice</legend>
          {allowOriginalVoice && (
            <div className="field">
              <label>Audio & Voice Mode</label>
              <div className="btn-row" style={{ margin: '4px 0 8px', gap: 6 }}>
                <button
                  type="button"
                  className={`btn btn-sm ${form.narration_preference === 'original_audio' ? 'btn-primary' : 'btn-subtle'}`}
                  style={{ fontSize: '0.8rem', padding: '4px 10px' }}
                  onClick={() => {
                    const next = { ...form, narration_preference: 'original_audio' as const };
                    next.source_audio_volume = 1.0;
                    next.narration_audio_volume = 0.0;
                    next.bgm_volume = 0.08;
                    onChange(next);
                  }}
                >
                  🎙️ Original Voice / Dialogue
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${form.narration_preference !== 'original_audio' ? 'btn-primary' : 'btn-subtle'}`}
                  style={{ fontSize: '0.8rem', padding: '4px 10px' }}
                  onClick={() => {
                    const next = { ...form, narration_preference: 'narrated' as const };
                    next.source_audio_volume = 0.06;
                    next.narration_audio_volume = 1.0;
                    next.bgm_volume = 0.12;
                    onChange(next);
                  }}
                >
                  🤖 AI Voiceover Narration
                </button>
              </div>
              <div className="hint">
                {form.narration_preference === 'original_audio'
                  ? '🎙️ Original Voice: Preserves 100% of the character voices & scene dialogue. Subtitles highlight character words. Recommended BGM is subtle ambient at 8% volume.'
                  : '🤖 AI Voiceover: Synthesizes AI narration and auto-ducks original background sound down to 6%.'}
              </div>
            </div>
          )}

          <div className="field">
            <label htmlFor="gc-src">
              Source (original) audio: {Math.round(form.source_audio_volume * 100)}%
            </label>
            <input id="gc-src" type="range" min={0} max={1} step={0.01}
              value={form.source_audio_volume}
              onChange={(e) => set('source_audio_volume', Number(e.target.value))} />
          </div>

          {form.narration_preference !== 'original_audio' && (
            <div className="field">
              <label htmlFor="gc-nar">
                Narration volume: {Math.round(form.narration_audio_volume * 100)}%
              </label>
              <input id="gc-nar" type="range" min={0} max={2} step={0.05}
                value={form.narration_audio_volume}
                onChange={(e) => set('narration_audio_volume', Number(e.target.value))} />
            </div>
          )}

          <div className="field" style={{ marginTop: 6 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <label htmlFor="gc-bgm-vol">
                Background Music (BGM): {Math.round((form.bgm_volume ?? 0.12) * 100)}%
              </label>
              <div style={{ display: 'flex', gap: 4 }}>
                {[
                  { label: 'Mute (0%)', val: 0 },
                  { label: 'Subtle 8% (Recommended)', val: 0.08 },
                  { label: 'Standard 12%', val: 0.12 },
                  { label: '20%', val: 0.20 },
                ].map((preset) => (
                  <button
                    key={preset.val}
                    type="button"
                    className={`chip ${form.bgm_volume === preset.val ? 'active' : 'ghost'}`}
                    style={{ padding: '1px 6px', fontSize: 10 }}
                    onClick={() => set('bgm_volume', preset.val)}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </div>
            <input id="gc-bgm-vol" type="range" min={0} max={0.5} step={0.01}
              value={form.bgm_volume ?? 0.12}
              onChange={(e) => set('bgm_volume', Number(e.target.value))} />
            <div className="hint">
              Auto-ducks automatically when character or voiceover speech is present.
            </div>
          </div>

          {/* BGM Track Selector */}
          <div className="field" style={{ marginTop: 10 }}>
            <label htmlFor="gc-bgm-track">Background Music Track</label>
            <select
              id="gc-bgm-track"
              value={form.bgm_track || ''}
              onChange={(e) => set('bgm_track', e.target.value)}
            >
              <option value="">🤖 Auto (AI Scene Mood Match — Recommended)</option>
              <option value="none">🔇 None / Mute BGM</option>
              {uploadedMusic.length > 0 && <optgroup label="Uploaded music">
                {uploadedMusic.map((track) => <option key={track.id} value={track.id}>
                  {track.title}
                </option>)}
              </optgroup>}
              {verifiedMusic.length > 0 && <optgroup label="Verified credited music">
                {verifiedMusic.map((track) => <option key={track.id} value={track.id}>{track.title}</option>)}
              </optgroup>}
              <optgroup label="Legacy music (license unverified)">
                <option value="suspense_dark_drone">⚡ Dark Ambient Tension Drone (Suspense)</option>
                <option value="suspense_ticking_pulse">⏱️ Ticking Clock & Urgency Pulse (Countdown)</option>
                <option value="suspense_mystery_dusk">🌌 Eerie Shadow Investigation (Mystery)</option>
                <option value="action_driving_synth">🔥 Driving Action Synth Pulse (Action)</option>
                <option value="action_cyber_momentum">💥 Cyberpunk Combat Momentum (Combat)</option>
                <option value="drama_melancholy_pad">🎭 Cinematic Melancholy Strings (Drama)</option>
                <option value="drama_somber_piano">🥀 Somber Emotional Atmosphere (Sad / Downfall)</option>
                <option value="comedy_quirky_groove">🎪 Playful Whimsical Bounce (Comedy / Meme)</option>
                <option value="comedy_snappy_bass">🎷 Funky Casual Staccato (Banter / Fun)</option>
                <option value="neutral_warm_lofi">☕ Warm Lo-Fi Study Beats (Chill / Explainer)</option>
                <option value="chill_dreamy_ambient">☁️ Dreamy Cloudscape Pad (Relaxing)</option>
                <option value="epic_heroic_rise">🏆 Cinematic Heroic Climax (Epic Victory)</option>
                <option value="phonk_drift_bass">🎧 Midnight Drift 808 Bass (Phonk / Viral)</option>
              </optgroup>
            </select>
            <label htmlFor="gc-upload-music">Upload music, including YouTube Audio Library tracks</label>
            <p className="hint">
              Download a track from <a href="https://www.youtube.com/audiolibrary" target="_blank" rel="noreferrer">YouTube Audio Library</a>,
              then upload it here with any required attribution.
            </p>
            <label htmlFor="gc-music-mood">Mood for uploaded track</label>
            <select id="gc-music-mood" value={musicMood} onChange={(event) => setMusicMood(event.target.value)}>
              {['suspense', 'action', 'drama', 'mystery', 'comedy', 'epic', 'chill', 'neutral', 'phonk']
                .map((mood) => <option key={mood} value={mood}>{mood}</option>)}
            </select>
            <input id="gc-upload-music" type="file" accept="audio/*" onChange={async (event) => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (!file) return;
              const credit = window.prompt('Paste required track credit, or leave blank if none is required:', '');
              if (credit === null) return;
              const body = new FormData();
              body.append('file', file);
              body.append('attribution', credit);
              body.append('mood', musicMood);
              try {
                setMusicError('');
                const response = await fetch(`${API_URL}/music/upload`, { method: 'POST', body });
                if (!response.ok) throw new Error('Music upload failed.');
                const { track } = await response.json() as { track: { id: string; title: string } };
                setUploadedMusic((tracks) => [...tracks, track]);
                set('bgm_track', track.id);
              } catch (error) {
                setMusicError(error instanceof Error ? error.message : 'Music upload failed.');
              }
            }} />
            {musicError && <p role="alert">{musicError}</p>}
            <div className="hint">
              Auto mode automatically analyzes the scene tone and binds the matching royalty-free music track on-the-fly.
            </div>
          </div>

          {/* Anti-Copyright Dialogue Shield & Video Signature Mitigation */}
          {showShield && (
            <div className="field" style={{ marginTop: 10, padding: '12px 14px', background: 'var(--panel-2)', borderRadius: 6, border: '1px solid var(--border)' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontWeight: 600 }}>
                <input
                  type="checkbox"
                  checked={form.anti_copyright_shield ?? true}
                  onChange={(e) => set('anti_copyright_shield', e.target.checked)}
                />
                🎚️ Dialogue Audio Processing (Default ON)
              </label>
              <div className="hint" style={{ marginTop: 4 }}>
                {form.anti_copyright_shield ?? true
                  ? form.narration_preference === 'original_audio'
                    ? 'ACTIVE: Applies a 180Hz–4kHz dialogue bandpass and a slight synchronized playback-speed adjustment.'
                    : 'ACTIVE: Applies a dialogue bandpass and a slight tempo adjustment to the source-audio bed.'
                  : 'DISABLED: Source audio is mixed without the dialogue bandpass or tempo processing.'}
              </div>

              <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--border)', display: 'flex', flexDirection: 'column', gap: 8 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontSize: '0.9rem', fontWeight: 500 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(form.zoom_effect || (form.zoom_scale && form.zoom_scale > 1.0))}
                    onChange={(e) => {
                      set('zoom_effect', e.target.checked);
                      set('zoom_scale', e.target.checked ? 1.06 : 1.0);
                    }}
                  />
                  🔍 Center Zoom Effect (106% micro-crop)
                </label>
                <div className="hint" style={{ fontSize: '0.8rem', marginLeft: 24, marginTop: -2 }}>
                  Punches in by 106% on centered and framed footage for a closer composition.
                </div>

                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontSize: '0.9rem', fontWeight: 500 }}>
                  <input
                    type="checkbox"
                    checked={form.color_grade_enabled ?? false}
                    onChange={(e) => set('color_grade_enabled', e.target.checked)}
                  />
                  🎨 Vibrant Color Grade (+5% Contrast & Saturation)
                </label>
                <div className="hint" style={{ fontSize: '0.8rem', marginLeft: 24, marginTop: -2 }}>
                  Boosts contrast (+5%) and saturation (+5%) for crisp, punchy mobile visuals.
                </div>
              </div>
            </div>
          )}
        </fieldset>
      )}

      {showGenerationOptions && (showFraming || showNarration || showAudio) && (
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
      )}
    </div>
  );
}




/** Inline (non-modal) usage — the batches page and wizard control their own submit. */
export function useGenerateConfigForm(storageKey?: string) {
  const options = useGenerationOptions();
  const defaults = options.data?.defaults ?? DEFAULT_FORM;
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [synced, setSynced] = useState(false);
  useEffect(() => {
    if (options.data && !synced) {
      let merged = options.data.defaults;
      if (storageKey && typeof window !== 'undefined') {
        try {
          const raw = localStorage.getItem(storageKey);
          if (raw) {
            const saved = JSON.parse(raw) as Partial<FormState>;
            if (saved && typeof saved === 'object') {
              merged = { ...options.data.defaults, ...saved };
            }
          }
        } catch {
          // ignore corrupt localStorage
        }
      }
      setForm(merged);
      setSynced(true);
    }
  }, [options.data, synced, storageKey]);
  useEffect(() => {
    if (!synced || !storageKey || typeof window === 'undefined') return;
    try {
      localStorage.setItem(storageKey, JSON.stringify(form));
    } catch {
      // ignore storage quota errors
    }
  }, [form, synced, storageKey]);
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
