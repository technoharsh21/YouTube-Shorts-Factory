'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { api, mediaUrl, uploadWithProgress, useApi } from '@/lib/api';
import { Card, PageHeader } from '@/components/ui';
import { TimelineSectionEditor, type TimelineCut } from '@/components/timeline-section-editor';

type Source = { id: string; filename: string; duration_s: number | null };
type CoreStyle = {
  voice: 'original' | 'dub';
  output_language: string;
  tts_voice: string;
  resolution: '720x1280' | '1080x1920';
  layout: 'centered_blur' | 'window_60' | 'full_bleed' | 'centered_black';
  label_x: number;
  label_y: number;
  label_size: number;
  title_enabled: boolean;
  title_text: string;
  title_x: number;
  title_y: number;
  title_size: number;
  logo_enabled: boolean;
  logo_x: number;
  logo_y: number;
  logo_width: number;
  logo_opacity: number;
  bgm_track: string;
  bgm_volume: number;
  ai_label: boolean;
};
const DEFAULT_STYLE: CoreStyle = {
  voice: 'original',
  output_language: 'hi',
  tts_voice: '',
  resolution: '1080x1920',
  layout: 'centered_black',
  label_x: 50,
  label_y: 60,
  label_size: 32,
  title_enabled: false,
  title_text: '',
  title_x: 50,
  title_y: 18,
  title_size: 36,
  logo_enabled: false,
  logo_x: 5,
  logo_y: 8,
  logo_width: 14,
  logo_opacity: 0.6,
  bgm_track: 'none',
  bgm_volume: 0.12,
  ai_label: true,
};
type MusicTrack = {
  id: string;
  title: string;
  mood: string;
  intensity?: string;
  is_custom?: boolean;
};
type MusicCatalog = {
  tracks: MusicTrack[];
  curated: MusicTrack[];
  custom: MusicTrack[];
};
type VoiceOption = {
  id: string;
  label: string;
  is_default: boolean;
  language: string;
  supported_languages: string[];
  provider: string;
};
type Compilation = {
  id: string;
  status: string;
  label: string;
  moments: { candidate_id: string; start_s: number; end_s: number }[];
  source_ids: string[];
  short_id: string | null;
  error: string | null;
  style: CoreStyle;
  steps: Record<string, { status: string; error: string | null }>;
};
type CoreBatch = {
  id: string;
  status: string;
  label: string;
  language: string;
  moments_per_short: number;
  source_ids: string[];
  sources_total: number;
  sources_analyzed: number;
  runs_total: number;
  runs_completed: number;
  runs_failed: number;
  pool_unused_count: number;
  pool_used_count: number;
  compilations: Compilation[];
  error: string | null;
  style: CoreStyle;
};
type Branding = { exists: boolean; url: string | null };

export default function CoreCreator({ projectId }: { projectId: string }) {
  const sources = useApi<Source[]>(`/sources/project/${projectId}`);
  const batches = useApi<CoreBatch[]>(`/core/batches/project/${projectId}`);
  const branding = useApi<Branding>('/branding/logo');
  const voices = useApi<VoiceOption[]>('/render/voices');
  const musicCatalog = useApi<MusicCatalog>('/music/catalog');

  const [selected, setSelected] = useState<string[]>([]);
  const [cuts, setCuts] = useState<Record<string, TimelineCut[]>>({});
  const [label, setLabel] = useState('CORE :');
  const [language, setLanguage] = useState('hi');
  const [momentsPerShort, setMomentsPerShort] = useState(5);
  const [style, setStyle] = useState<CoreStyle>(DEFAULT_STYLE);
  const [activeBatch, setActiveBatch] = useState<CoreBatch | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const dragging = useRef<'label' | 'title' | 'logo' | null>(null);
  const logoTouched = useRef(false);

  useEffect(() => {
    if (!logoTouched.current && branding.data?.exists) {
      setStyle(s => (s.logo_enabled ? s : { ...s, logo_enabled: true }));
    }
  }, [branding.data?.exists]);

  useEffect(() => {
    if (!activeBatch) return;
    const stillWorking =
      activeBatch.status === 'running' ||
      activeBatch.compilations.some(c => c.status === 'rendering' || c.status === 'draft');
    if (!stillWorking) return;
    const timer = setInterval(() => {
      void api<CoreBatch>(`/core/batches/${activeBatch.id}`)
        .then(updated => {
          setActiveBatch(updated);
          if (updated.status === 'completed' && !updated.compilations.some(c => c.status === 'rendering')) {
            void batches.refresh();
          }
        })
        .catch(e => setError(String(e)));
    }, 3000);
    return () => clearInterval(timer);
  }, [activeBatch, batches]);

  async function uploadVideoFiles(files: File[]) {
    const videos = files.filter(f => f.type.startsWith('video/') || /\.(mp4|mov|mkv|avi|webm|m4v)$/i.test(f.name));
    if (!videos.length) return;
    setBusy(true);
    setError('');
    try {
      for (const file of videos) {
        const form = new FormData();
        form.append('project_id', projectId);
        form.append('file', file);
        await uploadWithProgress('/sources/upload', form, () => {});
      }
      await sources.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function startBatch() {
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const sourceIds = (sources.data ?? []).map(s => s.id);
      if (!sourceIds.length) throw new Error('Upload at least one video first.');
      if (!label.trim()) throw new Error('Enter a compilation label.');
      const batch = await api<CoreBatch>('/core/batches', {
        method: 'POST',
        json: {
          project_id: projectId,
          source_ids: sourceIds,
          label: label.trim(),
          language: language.trim() || 'hi',
          moments_per_short: Math.max(1, Math.min(20, momentsPerShort)),
          style,
          timeline_cuts: cuts,
        },
      });
      setActiveBatch(batch);
      setMessage('Batch started! AI is scanning your videos and rendering Shorts as moments are ready.');
      await batches.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function retryCompilation(compilationId: string) {
    setBusy(true);
    setError('');
    try {
      await api(`/core/${compilationId}/retry`, { method: 'POST' });
      if (activeBatch) {
        setActiveBatch(await api<CoreBatch>(`/core/batches/${activeBatch.id}`));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function moveOverlay(e: PointerEvent<HTMLDivElement>, target: 'label' | 'title' | 'logo') {
    if (dragging.current !== target) return;
    const box = e.currentTarget.parentElement?.getBoundingClientRect();
    if (!box) return;
    const x = Math.max(0, Math.min(100, ((e.clientX - box.left) / box.width) * 100));
    const y = Math.max(0, Math.min(100, ((e.clientY - box.top) / box.height) * 100));
    setStyle(s =>
      target === 'label'
        ? { ...s, label_x: x, label_y: y }
        : target === 'title'
        ? { ...s, title_x: x, title_y: y }
        : { ...s, logo_x: x, logo_y: y }
    );
  }

  function nudgeOverlay(e: KeyboardEvent<HTMLDivElement>, target: 'label' | 'title' | 'logo') {
    const step = e.shiftKey ? 5 : 1;
    const dx = e.key === 'ArrowRight' ? step : e.key === 'ArrowLeft' ? -step : 0;
    const dy = e.key === 'ArrowDown' ? step : e.key === 'ArrowUp' ? -step : 0;
    if (!dx && !dy) return;
    e.preventDefault();
    setStyle(s =>
      target === 'label'
        ? {
            ...s,
            label_x: Math.max(0, Math.min(100, s.label_x + dx)),
            label_y: Math.max(0, Math.min(100, s.label_y + dy)),
          }
        : target === 'title'
        ? {
            ...s,
            title_x: Math.max(0, Math.min(100, s.title_x + dx)),
            title_y: Math.max(0, Math.min(100, s.title_y + dy)),
          }
        : {
            ...s,
            logo_x: Math.max(0, Math.min(100, s.logo_x + dx)),
            logo_y: Math.max(0, Math.min(100, s.logo_y + dy)),
          }
    );
  }

  const allSourceIds = (sources.data ?? []).map(s => s.id);

  return (
    <>
      <PageHeader
        title="Core Compilation Factory"
        subtitle="Bulk upload videos, auto-discover 3–8s funny moments at your AI quota, and render Core Shorts in parallel."
        actions={
          <div className="btn-row">
            {activeBatch && (
              <button
                className="secondary"
                onClick={() => {
                  setActiveBatch(null);
                  setError('');
                  setMessage('');
                }}
              >
                + New batch
              </button>
            )}
            <Link className="secondary" href="/projects">
              ← All projects
            </Link>
          </div>
        }
      />

      {error && (
        <Card>
          <p className="err">{error}</p>
        </Card>
      )}
      {message && (
        <Card>
          <p>{message}</p>
        </Card>
      )}

      {!activeBatch && (
        <>
          <Card>
            <details>
              <summary style={{ fontWeight: 700, fontSize: 16, cursor: 'pointer' }}>
                1. Upload videos &amp; cut scenes ({allSourceIds.length})
              </summary>
            <div style={{ marginTop: 12 }}>
              <label
                onDragOver={e => {
                  e.preventDefault();
                  if (!busy) setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={e => {
                  e.preventDefault();
                  setDragOver(false);
                  if (!busy) void uploadVideoFiles(Array.from(e.dataTransfer.files ?? []));
                }}
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 6,
                  padding: '20px 16px',
                  marginBottom: 12,
                  border: `2px dashed ${dragOver ? 'var(--accent, #3b82f6)' : 'var(--border, #444)'}`,
                  borderRadius: 8,
                  background: dragOver ? 'rgba(59, 130, 246, 0.08)' : 'transparent',
                  cursor: busy ? 'not-allowed' : 'pointer',
                  textAlign: 'center',
                }}
              >
                <strong>{busy ? 'Uploading videos…' : 'Drag & drop videos here, or click to browse'}</strong>
                <span className="hint">
                  {allSourceIds.length > 0
                    ? `All ${allSourceIds.length} uploaded video(s) will be used.`
                    : 'Supports multiple MP4, MOV, MKV, or WebM files at once.'}
                </span>
                <input
                  type="file"
                  accept="video/*"
                  multiple
                  disabled={busy}
                  style={{ display: 'none' }}
                  onChange={e => {
                    void uploadVideoFiles(Array.from(e.target.files ?? []));
                    e.currentTarget.value = '';
                  }}
                />
              </label>
            </div>

            {sources.data?.length === 0 && (
              <p className="hint">No videos in this project yet. Upload videos above to get started.</p>
            )}

            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {sources.data?.map(src => {
                const cutCount = (cuts[src.id] ?? []).length;
                return (
                  <details
                    key={src.id}
                    style={{
                      border: '1px solid var(--border, #333)',
                      borderRadius: 8,
                      padding: '8px 12px',
                    }}
                  >
                    <summary style={{ fontWeight: 700, cursor: 'pointer' }}>
                      {src.filename}
                      {src.duration_s ? (
                        <span className="hint" style={{ fontWeight: 400, marginLeft: 8 }}>
                          ({Math.round(src.duration_s)}s)
                        </span>
                      ) : null}
                      {cutCount > 0 && (
                        <span className="hint" style={{ fontWeight: 400, marginLeft: 8 }}>
                          · {cutCount} cut{cutCount === 1 ? '' : 's'}
                        </span>
                      )}
                    </summary>
                    <div style={{ marginTop: 10 }}>
                      <TimelineSectionEditor
                        cuts={cuts[src.id] ?? []}
                        onChange={next => setCuts(current => ({ ...current, [src.id]: next }))}
                        sourceDurationS={src.duration_s}
                        sourceId={src.id}
                      />
                    </div>
                  </details>
                );
              })}
            </div>
            </details>
          </Card>

          <Card>
            <details>
              <summary style={{ fontWeight: 700, fontSize: 16, cursor: 'pointer' }}>
                2. Compilation settings &amp; presentation
              </summary>
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 24,
                alignItems: 'flex-start',
                marginTop: 12,
              }}
            >
              {/* Left: Live 9:16 Portrait Canvas */}
              <div style={{ flex: '0 0 240px' }}>
                <div
                  style={{
                    position: 'relative',
                    width: 240,
                    height: 426,
                    background: '#000',
                    overflow: 'hidden',
                    touchAction: 'none',
                    borderRadius: 8,
                    border: '1px solid var(--border, #333)',
                  }}
                  aria-label="Core layout preview"
                >
                  {(style.layout === 'window_60' || style.layout === 'centered_blur') && (
                    <div
                      style={{
                        position: 'absolute',
                        inset: 0,
                        background:
                          'radial-gradient(circle at 30% 35%, rgba(56,189,248,0.28), transparent 60%), linear-gradient(135deg, #1e293b 0%, #334155 50%, #0f172a 100%)',
                        filter: 'blur(6px)',
                        transform: 'scale(1.1)',
                      }}
                    />
                  )}
                  <div
                    style={{
                      position: 'absolute',
                      left: 0,
                      width: '100%',
                      height:
                        style.layout === 'full_bleed'
                          ? '100%'
                          : style.layout === 'window_60'
                          ? '60%'
                          : '32%',
                      top:
                        style.layout === 'full_bleed'
                          ? 0
                          : style.layout === 'window_60'
                          ? '20%'
                          : '34%',
                      background:
                        style.layout === 'full_bleed'
                          ? 'linear-gradient(180deg, #1e293b 0%, #0f172a 100%)'
                          : 'linear-gradient(135deg, rgba(79,70,229,0.55) 0%, rgba(6,182,212,0.55) 100%)',
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: 'rgba(255,255,255,0.85)',
                      fontSize: 11,
                      fontWeight: 700,
                      borderTop: style.layout === 'full_bleed' ? 'none' : '1.5px solid rgba(56,189,248,0.65)',
                      borderBottom: style.layout === 'full_bleed' ? 'none' : '1.5px solid rgba(56,189,248,0.65)',
                    }}
                  >
                    <span>
                      {style.layout === 'full_bleed'
                        ? '9:16 Full Bleed Video'
                        : style.layout === 'window_60'
                        ? '60% Video Window'
                        : 'Video Frame (16:9)'}
                    </span>
                    <span style={{ fontSize: 9, fontWeight: 400, opacity: 0.7, marginTop: 2 }}>
                      {style.resolution}
                    </span>
                  </div>
                  <div
                    role="button"
                    tabIndex={0}
                    aria-label="Drag Core label"
                    title="Drag label to position"
                    onPointerDown={e => {
                      dragging.current = 'label';
                      e.currentTarget.setPointerCapture(e.pointerId);
                    }}
                    onPointerMove={e => moveOverlay(e, 'label')}
                    onPointerUp={() => {
                      dragging.current = null;
                    }}
                    onKeyDown={e => nudgeOverlay(e, 'label')}
                    style={{
                      position: 'absolute',
                      left: `${style.label_x}%`,
                      top: `${style.label_y}%`,
                      transform: 'translate(-50%, -50%)',
                      color: 'white',
                      fontSize: Math.max(8, Math.round((style.label_size ?? 32) / 3)),
                      fontWeight: 800,
                      WebkitTextStroke: '2px black',
                      paintOrder: 'stroke fill',
                      cursor: 'grab',
                      whiteSpace: 'nowrap',
                      userSelect: 'none',
                    }}
                  >
                    {label}
                  </div>
                  {style.title_enabled && (
                    <div
                      role="button"
                      tabIndex={0}
                      aria-label="Drag video title"
                      title="Drag title to position"
                      onPointerDown={e => {
                        dragging.current = 'title';
                        e.currentTarget.setPointerCapture(e.pointerId);
                      }}
                      onPointerMove={e => moveOverlay(e, 'title')}
                      onPointerUp={() => {
                        dragging.current = null;
                      }}
                      onKeyDown={e => nudgeOverlay(e, 'title')}
                      style={{
                        position: 'absolute',
                        left: `${style.title_x}%`,
                        top: `${style.title_y}%`,
                        transform: 'translate(-50%, -50%)',
                        color: 'white',
                        fontSize: Math.max(8, Math.round((style.title_size ?? 36) / 3)),
                        fontWeight: 800,
                        WebkitTextStroke: '2px black',
                        paintOrder: 'stroke fill',
                        cursor: 'grab',
                        whiteSpace: 'nowrap',
                        userSelect: 'none',
                      }}
                    >
                      {style.title_text.trim() || 'VIDEO TITLE'}
                    </div>
                  )}
                  {style.logo_enabled && branding.data?.url && (
                    <div
                      role="button"
                      tabIndex={0}
                      aria-label="Drag channel logo"
                      title="Drag logo to position"
                      onPointerDown={e => {
                        dragging.current = 'logo';
                        e.currentTarget.setPointerCapture(e.pointerId);
                      }}
                      onPointerMove={e => moveOverlay(e, 'logo')}
                      onPointerUp={() => {
                        dragging.current = null;
                      }}
                      onKeyDown={e => nudgeOverlay(e, 'logo')}
                      style={{
                        position: 'absolute',
                        left: `${style.logo_x}%`,
                        top: `${style.logo_y}%`,
                        width: `${style.logo_width}%`,
                        cursor: 'grab',
                        touchAction: 'none',
                      }}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={mediaUrl(branding.data.url)}
                        alt="Channel logo"
                        draggable={false}
                        style={{ width: '100%', opacity: style.logo_opacity, pointerEvents: 'none' }}
                      />
                    </div>
                  )}
                </div>
                <p className="hint" style={{ marginTop: 6, fontSize: 11 }}>
                  Drag the label or logo on the 9:16 preview.
                </p>
              </div>

              {/* Right: Settings & Framing Controls */}
              <div style={{ flex: '1 1 380px', display: 'flex', flexDirection: 'column', gap: 18 }}>
                {/* Group 1: Core & Language */}
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))',
                    gap: 12,
                  }}
                >
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>Compilation label {style.ai_label ? '(fallback)' : ''}</span>
                    <input
                      value={label}
                      maxLength={100}
                      onChange={e => setLabel(e.target.value)}
                      placeholder="SHINCHAN CORE :"
                    />
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, marginTop: 2 }}>
                      <input
                        type="checkbox"
                        checked={style.ai_label}
                        onChange={e => setStyle(s => ({ ...s, ai_label: e.target.checked }))}
                      />
                      <span>✨ AI generate label from found moments</span>
                    </label>
                  </label>
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>Source video language</span>
                    <select value={language} onChange={e => setLanguage(e.target.value)}>
                      <option value="hi">Hindi (hi)</option>
                      <option value="gu">Gujarati (gu)</option>
                      <option value="en">English (en)</option>
                      <option value="ja">Japanese (ja)</option>
                    </select>
                  </label>
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>Moments / Short</span>
                    <input
                      type="number"
                      min={1}
                      max={20}
                      value={momentsPerShort}
                      onChange={e => setMomentsPerShort(Number(e.target.value))}
                    />
                  </label>
                </div>

                {/* Group 2: Audio & Dubbing */}
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))',
                    gap: 12,
                  }}
                >
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>Dialogue voice</span>
                    <select
                      value={style.voice}
                      onChange={e => {
                        const nextVoice = e.target.value as CoreStyle['voice'];
                        const matching = (voices.data ?? []).filter(
                          v =>
                            v.language === style.output_language ||
                            v.supported_languages?.includes(style.output_language)
                        );
                        setStyle(s => ({
                          ...s,
                          voice: nextVoice,
                          tts_voice:
                            nextVoice === 'dub' && !s.tts_voice && matching[0] ? matching[0].id : s.tts_voice,
                        }));
                      }}
                    >
                      <option value="original">Original source audio (default)</option>
                      <option value="dub">AI Dubbing — translate &amp; convert dialogue</option>
                    </select>
                  </label>
                  {style.voice === 'dub' && (
                    <>
                      <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <span>Output language</span>
                        <select
                          value={style.output_language}
                          onChange={e => {
                            const lang = e.target.value;
                            const matching = (voices.data ?? []).filter(
                              v => v.language === lang || v.supported_languages?.includes(lang)
                            );
                            setStyle(s => ({
                              ...s,
                              output_language: lang,
                              tts_voice: matching[0]?.id ?? '',
                            }));
                          }}
                        >
                          <option value="hi">Hindi (hi)</option>
                          <option value="gu">Gujarati (gu)</option>
                          <option value="en">English (en)</option>
                        </select>
                      </label>
                      <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <span>Dubbing voice</span>
                        <select
                          value={style.tts_voice}
                          onChange={e => setStyle(s => ({ ...s, tts_voice: e.target.value }))}
                        >
                          {(voices.data ?? [])
                            .filter(
                              v =>
                                v.language === style.output_language ||
                                v.supported_languages?.includes(style.output_language)
                            )
                            .map(v => (
                              <option key={v.id} value={v.id}>
                                {v.label} ({v.provider})
                              </option>
                            ))}
                        </select>
                      </label>
                    </>
                  )}
                </div>

                {/* Background Music & Volume */}
                <div
                  style={{
                    border: '1px solid var(--border, #333)',
                    borderRadius: 8,
                    padding: '10px 12px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                    <span style={{ fontWeight: 700, fontSize: 13 }}>Background Music</span>
                    <span className="hint" style={{ fontSize: 11 }}>
                      AI Auto-Select picks music after moments are discovered
                    </span>
                  </div>

                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>Music track</span>
                    <select
                      value={style.bgm_track}
                      onChange={e => setStyle(s => ({ ...s, bgm_track: e.target.value }))}
                    >
                      <option value="none">🔇 None (no background music)</option>
                      <option value="auto">🤖 AI Auto-Select (picks music from found moments)</option>
                      {(musicCatalog.data?.custom ?? []).length > 0 && (
                        <optgroup label="Uploaded music">
                          {(musicCatalog.data?.custom ?? []).map(t => (
                            <option key={t.id} value={t.id}>
                              {t.title} ({t.mood})
                            </option>
                          ))}
                        </optgroup>
                      )}
                      {(musicCatalog.data?.curated ?? []).length > 0 && (
                        <optgroup label="Royalty-free catalog">
                          {(musicCatalog.data?.curated ?? []).map(t => (
                            <option key={t.id} value={t.id}>
                              {t.title} ({t.mood})
                            </option>
                          ))}
                        </optgroup>
                      )}
                    </select>
                  </label>

                  {style.bgm_track !== 'none' && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <label htmlFor="core-bgm-volume" style={{ fontSize: 13 }}>
                          Music volume: <strong>{Math.round(style.bgm_volume * 100)}%</strong>
                        </label>
                        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                          {[0, 0.12, 0.25, 0.5, 1].map(val => (
                            <button
                              key={val}
                              type="button"
                              className={`chip ${Math.abs(style.bgm_volume - val) < 0.005 ? 'active' : 'ghost'}`}
                              style={{ padding: '1px 6px', fontSize: 10 }}
                              onClick={() => setStyle(s => ({ ...s, bgm_volume: val }))}
                            >
                              {Math.round(val * 100)}%
                            </button>
                          ))}
                        </div>
                      </div>
                      <input
                        id="core-bgm-volume"
                        type="range"
                        min={0}
                        max={1}
                        step={0.01}
                        value={style.bgm_volume}
                        onChange={e => setStyle(s => ({ ...s, bgm_volume: Number(e.target.value) }))}
                      />
                      {style.bgm_track !== 'auto' && (
                        <audio
                          controls
                          preload="none"
                          src={mediaUrl(`/music/stream/${encodeURIComponent(style.bgm_track)}`)}
                          style={{ width: '100%', height: 32, marginTop: 2 }}
                        />
                      )}
                    </div>
                  )}
                </div>

                {/* Group 3: Framing & Layout Strategy */}
                <div className="field" style={{ margin: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
                    <label style={{ margin: 0, fontWeight: 700, fontSize: 13 }}>
                      Framing &amp; Layout Strategy
                    </label>
                    {branding.data?.exists && (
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
                        ✓ Channel Logo Ready
                      </span>
                    )}
                  </div>

                  <div className="btn-row" style={{ margin: '4px 0', gap: 6, flexWrap: 'wrap' }}>
                    {(
                      [
                        ['centered_black', 'Centered Black'],
                        ['centered_blur', 'Centered Blur'],
                        ['window_60', '🖼️ 60% Window'],
                        ['full_bleed', 'Full Bleed'],
                      ] as const
                    ).map(([key, text]) => (
                      <button
                        key={key}
                        type="button"
                        className={`chip ${style.layout === key ? 'active' : 'ghost'}`}
                        style={{
                          padding: '5px 10px',
                          fontSize: 12,
                          cursor: 'pointer',
                          border: style.layout === key ? '1px solid var(--accent)' : '1px solid var(--border)',
                          background: style.layout === key ? 'var(--accent-dim)' : 'transparent',
                        }}
                        onClick={() => setStyle(s => ({ ...s, layout: key }))}
                      >
                        {text}
                      </button>
                    ))}
                  </div>
                  <div className="hint" style={{ marginTop: 4 }}>
                    {style.layout === 'centered_black' &&
                      'Original video centered on a pure black 9:16 canvas (matches classic Core edits).'}
                    {style.layout === 'centered_blur' &&
                      'Original video centered with a gaussian-blurred background fill.'}
                    {style.layout === 'window_60' &&
                      'Video covers 60% of canvas height cropped to fill, with blurred background top and bottom.'}
                    {style.layout === 'full_bleed' &&
                      '9:16 full-bleed crop filling the entire canvas without letterboxing.'}
                  </div>
                </div>

                {/* Group 4: Label, Title & Logo Styling */}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: '140px 1fr',
                      gap: 12,
                      alignItems: 'center',
                    }}
                  >
                    <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      <span>Label Size (px)</span>
                      <input
                        type="number"
                        min={16}
                        max={96}
                        value={style.label_size}
                        onChange={e => setStyle(s => ({ ...s, label_size: Number(e.target.value) }))}
                      />
                    </label>
                    <span className="hint" style={{ paddingTop: 18 }}>
                      Drag the compilation label on the preview to reposition.
                    </span>
                  </div>

                  {/* Optional Video Title */}
                  <div
                    style={{
                      border: '1px solid var(--border, #333)',
                      borderRadius: 8,
                      padding: '10px 12px',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 10,
                    }}
                  >
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
                      <input
                        type="checkbox"
                        checked={style.title_enabled}
                        onChange={e => setStyle(s => ({ ...s, title_enabled: e.target.checked }))}
                      />
                      <span>Show video title</span>
                    </label>
                    {style.title_enabled && (
                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: '1fr 120px',
                          gap: 12,
                        }}
                      >
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <span>Video title</span>
                          <input
                            value={style.title_text}
                            maxLength={100}
                            placeholder="Wait till the end 💀"
                            onChange={e => setStyle(s => ({ ...s, title_text: e.target.value }))}
                          />
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <span>Title Size (px)</span>
                          <input
                            type="number"
                            min={16}
                            max={96}
                            value={style.title_size}
                            onChange={e => setStyle(s => ({ ...s, title_size: Number(e.target.value) }))}
                          />
                        </label>
                      </div>
                    )}
                  </div>

                  {/* Optional Channel Logo */}
                  <div
                    style={{
                      border: '1px solid var(--border, #333)',
                      borderRadius: 8,
                      padding: '10px 12px',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 10,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                      <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
                        <input
                          type="checkbox"
                          checked={style.logo_enabled}
                          disabled={!branding.data?.exists}
                          onChange={e => {
                            logoTouched.current = true;
                            setStyle(s => ({ ...s, logo_enabled: e.target.checked }));
                          }}
                        />
                        <span>Show channel logo</span>
                      </label>
                      {!branding.data?.exists && (
                        <Link href="/settings">Upload a logo in Branding</Link>
                      )}
                    </div>
                    {style.logo_enabled && (
                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: '1fr 1fr',
                          gap: 12,
                        }}
                      >
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <span>Logo Width (%)</span>
                          <input
                            type="number"
                            min={2}
                            max={50}
                            value={Math.round(style.logo_width)}
                            onChange={e => setStyle(s => ({ ...s, logo_width: Number(e.target.value) }))}
                          />
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <span>Logo Opacity</span>
                          <input
                            type="number"
                            min={0.05}
                            max={1}
                            step={0.05}
                            value={style.logo_opacity}
                            onChange={e => setStyle(s => ({ ...s, logo_opacity: Number(e.target.value) }))}
                          />
                        </label>
                      </div>
                    )}
                  </div>
                </div>

                {/* Start Action */}
                <div style={{ paddingTop: 4 }}>
                  <button disabled={busy || !allSourceIds.length} onClick={() => void startBatch()}>
                    {busy ? 'Starting batch…' : `Start Batch Core (${allSourceIds.length} videos)`}
                  </button>
                </div>
              </div>
            </div>
            </details>
          </Card>
        </>
      )}

      {activeBatch && (
        <Card title={`Batch Progress · ${activeBatch.label} (${activeBatch.status.toUpperCase()})`}>
          <div className="btn-row" style={{ gap: 20, flexWrap: 'wrap', marginBottom: 16 }}>
            <span>
              <strong>Analyzed:</strong> {activeBatch.sources_analyzed} / {activeBatch.sources_total}
            </span>
            <span>
              <strong>AI Discovery:</strong> {activeBatch.runs_completed} / {activeBatch.sources_total}
              {activeBatch.runs_failed > 0 ? ` (${activeBatch.runs_failed} failed)` : ''}
            </span>
            <span>
              <strong>Moments Pool:</strong> {activeBatch.pool_unused_count} waiting ·{' '}
              {activeBatch.pool_used_count} used
            </span>
            <span>
              <strong>Shorts Created:</strong> {activeBatch.compilations.length}
            </span>
          </div>

          {activeBatch.compilations.length === 0 && (
            <p className="hint">
              Waiting for {activeBatch.moments_per_short} moments to enter the pool to start the first render…
            </p>
          )}

          {activeBatch.compilations.map((comp, idx) => (
            <div
              key={comp.id}
              style={{
                borderTop: '1px solid var(--border, #333)',
                padding: '12px 0',
              }}
            >
              <div className="btn-row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
                <div>
                  <strong>
                    Short #{idx + 1} · {comp.label} · {comp.moments.length} moments
                  </strong>{' '}
                  · <span className="hint">{comp.status}</span>
                  {comp.error && <span className="err"> · {comp.error}</span>}
                  {Object.keys(comp.steps ?? {}).length > 0 && (
                    <div className="hint" style={{ fontSize: 12, marginTop: 4 }}>
                      Steps:{' '}
                      {(
                        [
                          ['core.bgm', 'AI Music & Label'],
                          ['core.render', 'Render'],
                          ['thumbnail', 'Thumbnail'],
                          ['metadata', 'Metadata'],
                        ] as const
                      )
                        .filter(([key]) => comp.steps[key])
                        .map(([key, name]) => `${name}: ${comp.steps[key].status}`)
                        .join(' · ')}
                      {comp.style?.bgm_track && comp.style.bgm_track !== 'none' && comp.style.bgm_track !== 'auto'
                        ? ` · Music: ${
                            musicCatalog.data?.tracks.find(t => t.id === comp.style.bgm_track)?.title ??
                            comp.style.bgm_track
                          } (${Math.round((comp.style.bgm_volume ?? 0.12) * 100)}%)`
                        : ''}
                    </div>
                  )}
                </div>
                <div className="btn-row">
                  {comp.status === 'completed' && comp.short_id && (
                    <a
                      className="btn secondary"
                      download={`core-short-${idx + 1}.mp4`}
                      href={mediaUrl(`/shorts/${comp.short_id}/media/video?download=1`)}
                    >
                      Download
                    </a>
                  )}
                  {(comp.status === 'failed' || comp.status === 'cancelled') && (
                    <button
                      className="secondary"
                      disabled={busy}
                      onClick={() => void retryCompilation(comp.id)}
                    >
                      Retry render
                    </button>
                  )}
                </div>
              </div>
              {comp.status === 'completed' && comp.short_id && (
                <video
                  controls
                  preload="metadata"
                  poster={mediaUrl(`/shorts/${comp.short_id}/media/thumbnail`)}
                  src={mediaUrl(`/shorts/${comp.short_id}/media/video`)}
                  style={{ maxWidth: 240, display: 'block', marginTop: 10, borderRadius: 6 }}
                />
              )}
            </div>
          ))}
        </Card>
      )}

      {!!batches.data?.length && (
        <Card>
          <details>
            <summary style={{ fontWeight: 700, fontSize: 16, cursor: 'pointer' }}>
              Recent Core batches ({batches.data.length})
            </summary>
            <div style={{ marginTop: 12 }}>
              {batches.data.map(b => (
                <p key={b.id}>
                  <button
                    className="secondary"
                    onClick={() => {
                      setActiveBatch(b);
                      setError('');
                      setMessage('');
                    }}
                  >
                    {b.label} · {b.status} · {b.sources_total} videos · {b.compilations.length} Shorts
                  </button>
                </p>
              ))}
            </div>
          </details>
        </Card>
      )}
    </>
  );
}
