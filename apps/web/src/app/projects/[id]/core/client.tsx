'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { api, mediaUrl, uploadWithProgress, useApi } from '@/lib/api';
import { Card, PageHeader } from '@/components/ui';
import { TimelineSectionEditor, type TimelineCut } from '@/components/timeline-section-editor';

type Source = { id: string; filename: string; duration_s: number | null };
type Run = { id: string; status: string; error?: string;
  requirements?: { production_style?: string; language?: string; timeline_cuts?: TimelineCut[] } };
type Suggestion = {
  candidate_id: string; source_id: string; source_name: string; start_s: number;
  end_s: number; text: string; reason: string; score: number;
};
type Moment = { candidate_id: string; start_s: number; end_s: number };
type CoreStyle = {
  voice: 'caleb' | 'original';
  resolution: '720x1280' | '1080x1920';
  layout: 'centered_blur' | 'window_60' | 'full_bleed' | 'centered_black';
  label_x: number; label_y: number; logo_enabled: boolean; logo_x: number;
  logo_y: number; logo_width: number; logo_opacity: number;
};
const DEFAULT_STYLE: CoreStyle = {
  voice: 'caleb',
  resolution: '720x1280', layout: 'centered_blur', label_x: 50, label_y: 60,
  logo_enabled: false, logo_x: 5, logo_y: 8, logo_width: 14, logo_opacity: 0.6,
};
type Compilation = {
  id: string; status: string; label: string; moments: Moment[]; source_ids: string[];
  short_id: string | null; error: string | null; style: CoreStyle;
  steps: Record<string, { status: string; error: string | null }>;
};
type Branding = { exists: boolean; url: string | null };
type GeneratedMetadata = { title: string | null; description: string | null; tags: string[];
  state: string; error: string | null };
type Analysis = { stages: { stage: string; status: string | null; error: string | null }[] };
const pause = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const cutKey = (items?: TimelineCut[] | null) => JSON.stringify((items ?? [])
  .map(c => [Math.round(c.start_s * 100) / 100, Math.round(c.end_s * 100) / 100]));

export default function CoreCreator({ projectId }: { projectId: string }) {
  const sources = useApi<Source[]>(`/sources/project/${projectId}`);
  const drafts = useApi<Compilation[]>(`/core/project/${projectId}`);
  const branding = useApi<Branding>('/branding/logo');
  const [selected, setSelected] = useState<string[]>([]);
  const [compilation, setCompilation] = useState<Compilation | null>(null);
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [moments, setMoments] = useState<Moment[]>([]);
  const [label, setLabel] = useState('CORE :');
  const [style, setStyle] = useState<CoreStyle>(DEFAULT_STYLE);
  const [cuts, setCuts] = useState<Record<string, TimelineCut[]>>({});
  const dragging = useRef<'label' | 'logo' | null>(null);
  const [language, setLanguage] = useState('hi');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const metadata = useApi<GeneratedMetadata>(compilation?.short_id
    && compilation.steps?.metadata?.status === 'COMPLETED'
    ? `/shorts/${compilation.short_id}/metadata` : null);

  async function openDraft(draft: Compilation) {
    setCompilation(draft); setMoments(draft.moments); setLabel(draft.label);
    setStyle(draft.style ?? DEFAULT_STYLE);
    setSelected(draft.source_ids); setMessage(''); setError('');
    try { setSuggestions(await api<Suggestion[]>(`/core/${draft.id}/suggestions`)); }
    catch (e) { setError(String(e)); }
  }

  useEffect(() => {
    if (!compilation || (compilation.status !== 'rendering' && !Object.values(
      compilation.steps ?? {},
    ).some(step => ['PENDING', 'RUNNING', 'RETRYING'].includes(step.status)))) return;
    const timer = setInterval(() => {
      void api<Compilation>(`/core/${compilation.id}`).then(setCompilation).catch(e => setError(String(e)));
    }, 3000);
    return () => clearInterval(timer);
  }, [compilation]);

  async function prepare() {
    setBusy(true); setError('');
    try {
      if (!selected.length) throw new Error('Select at least one video.');
      const runIds: string[] = [];
      for (const [index, id] of selected.entries()) {
        const src = sources.data?.find(s => s.id === id);
        setMessage(`Analyzing ${src?.filename ?? 'video'} (${index + 1}/${selected.length})…`);
        const check = await api<Analysis>(`/sources/${id}/analysis`);
        if (!check.stages.every(s => s.status === 'COMPLETED')) {
          await api(`/sources/${id}/analyze`, { method: 'POST' });
          let done = false;
          for (let i = 0; i < 1200; i++) {
            const progress = await api<Analysis>(`/sources/${id}/analysis`);
            const failed = progress.stages.find(s => s.status === 'FAILED');
            if (failed) throw new Error(`${src?.filename}: ${failed.error ?? 'analysis failed'}`);
            if (progress.stages.every(s => s.status === 'COMPLETED')) { done = true; break; }
            await pause(3000);
          }
          if (!done) throw new Error('Analysis timed out. Retry to resume.');
        }
        setMessage(`Finding funny moments in ${src?.filename ?? 'video'}…`);
        const sourceCuts = cuts[id] ?? [];
        const previous = await api<Run[]>(`/sources/${id}/candidate-runs`);
        let run = previous.find(r => r.requirements?.production_style === 'core_compilation'
          && r.requirements?.language === language && r.status === 'completed'
          && cutKey(r.requirements?.timeline_cuts) === cutKey(sourceCuts));
        if (!run) {
          const result = await api<{ run: Run }>('/candidate-runs/', {
            method: 'POST', json: { source_id: id, requirements: {
              count: 20, content_type: 'funny', moment_types: ['funny'],
              production_style: 'core_compilation', narration_preference: 'original_audio',
              min_duration_s: 3, max_duration_s: 12, language, timeline_cuts: sourceCuts,
              custom_instruction: 'Find self-contained comedic exchanges: setup, punchline and reaction. Do not invent dialogue.',
            } },
          });
          run = result.run;
          for (let i = 0; i < 1200 && run.status !== 'completed'; i++) {
            if (run.status === 'failed' || run.status === 'cancelled') {
              throw new Error(`${src?.filename}: ${run.error ?? 'moment search failed'}`);
            }
            await pause(3000);
            run = await api<Run>(`/candidate-runs/${run.id}`);
          }
          if (run.status !== 'completed') throw new Error('Moment search timed out. Retry to resume.');
        }
        runIds.push(run.id);
      }
      const draft = await api<Compilation>('/core/', {
        method: 'POST', json: { project_id: projectId, run_ids: runIds },
      });
      await openDraft(draft);
      const options = await api<Suggestion[]>(`/core/${draft.id}/suggestions`);
      setSuggestions(options);
      setMoments(options.slice(0, 5).map(({ candidate_id, start_s, end_s }) =>
        ({ candidate_id, start_s, end_s })));
      setMessage(options.length ? 'Review the suggestions and adjust the final sequence.'
        : 'No AI-assessed funny moments were found. Check the configured AI provider and source language, then retry with another source or a new analysis.');
      await drafts.refresh();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  async function saveAndRender() {
    if (!compilation) return;
    setBusy(true); setError('');
    try {
      await api(`/core/${compilation.id}`, { method: 'PUT', json: { label, moments, style } });
      const updated = await api<Compilation>(`/core/${compilation.id}/render`, { method: 'POST' });
      setCompilation(updated); await drafts.refresh();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  async function saveDraft() {
    if (!compilation) return;
    setBusy(true); setError('');
    try {
      const saved = await api<Compilation>(`/core/${compilation.id}`, {
        method: 'PUT', json: { label, moments, style },
      });
      setCompilation(saved); setMessage('Arrangement saved.');
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  async function saveStyle() {
    if (!compilation) return;
    setBusy(true); setError('');
    try {
      const saved = await api<Compilation>(`/core/${compilation.id}/style`, {
        method: 'PUT', json: style,
      });
      setCompilation(saved); setMessage('Presentation saved. Re-render to apply it to the video.');
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  async function generateSidecar(kind: 'thumbnail' | 'metadata') {
    if (!compilation?.short_id) return;
    setBusy(true); setError('');
    try {
      await api(`/shorts/${compilation.short_id}/${kind === 'metadata' ? 'metadata/generate' : 'thumbnail'}`,
        { method: 'POST' });
      setCompilation(await api<Compilation>(`/core/${compilation.id}`));
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  function moveOverlay(event: PointerEvent<HTMLDivElement>, kind: 'label' | 'logo') {
    if (dragging.current !== kind) return;
    const bounds = event.currentTarget.parentElement?.getBoundingClientRect();
    if (!bounds) return;
    const x = Math.max(0, Math.min(100, (event.clientX - bounds.left) * 100 / bounds.width));
    const y = Math.max(0, Math.min(100, (event.clientY - bounds.top) * 100 / bounds.height));
    setStyle(current => kind === 'label' ? { ...current, label_x: x, label_y: y }
      : { ...current, logo_x: Math.min(x, 100 - current.logo_width), logo_y: y });
  }

  function nudgeOverlay(event: KeyboardEvent<HTMLDivElement>, kind: 'label' | 'logo') {
    const dx = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0;
    const dy = event.key === 'ArrowUp' ? -1 : event.key === 'ArrowDown' ? 1 : 0;
    if (!dx && !dy) return;
    event.preventDefault();
    const clamp = (value: number, max = 100) => Math.min(max, Math.max(0, value));
    setStyle(s => kind === 'label'
      ? { ...s, label_x: clamp(s.label_x + dx), label_y: clamp(s.label_y + dy) }
      : { ...s, logo_x: clamp(s.logo_x + dx, 100 - s.logo_width), logo_y: clamp(s.logo_y + dy) });
  }

  const picked = new Set(moments.map(m => m.candidate_id));
  const total = moments.reduce((n, m) => n + m.end_s - m.start_s + 0.6, 0);
  const stageNames = ['Source videos', 'Analyze', 'Find moments', 'Arrange & style',
    'Render', 'Thumbnail & metadata', 'Review'];
  const activeStep = !compilation ? (busy ? (message.startsWith('Analyzing') ? 1 : 2) : 0)
    : compilation.status === 'draft' ? 3 : compilation.status === 'rendering' ? 4
    : compilation.steps?.thumbnail?.status === 'COMPLETED'
      && compilation.steps?.metadata?.status === 'COMPLETED' ? 6 : 5;
  const previewSource = suggestions.find(s => s.candidate_id === moments[0]?.candidate_id);
  return <>
    <PageHeader title="Create Core Compilation" subtitle="Combine funny moments from your videos into one Short."
      actions={<div style={{ display: 'flex', gap: 8 }}>
        {compilation && <button className="secondary" onClick={() => {
          setCompilation(null); setSelected([]); setMoments([]); setSuggestions([]); setError(''); setMessage('');
        }}>New compilation</button>}
        <Link className="secondary" href={`/projects/${projectId}/create`}>← Project workspace</Link>
      </div>} />
    <div className="card" aria-label="Core creation steps" style={{ marginBottom: 16 }}>
      {stageNames.map((step, index) => {
        const editable = compilation?.status === 'draft' || compilation?.status === 'completed';
        const enabled = index <= 2 ? true
          : index === 3 ? editable
          : index === 4 ? Boolean(compilation)
          : Boolean(compilation?.short_id);
        const target = index <= 2 ? 'core-source'
          : index === 3 ? 'core-arrange'
          : index === 4 ? (compilation?.status === 'draft' ? 'core-create' : 'core-status')
          : index === 5 ? 'core-finishing' : 'core-review';
        return <button key={step} type="button" disabled={!enabled}
          title={enabled ? `Go to ${step}` : `${step} — nothing to show yet`}
          onClick={() => document.getElementById(target)?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
          style={{ display: 'inline-block', margin: 4, padding: '6px 10px', borderRadius: 8,
            border: 'none', cursor: enabled ? 'pointer' : 'not-allowed',
            background: index === activeStep ? 'var(--accent)' : 'var(--surface, #282828)',
            color: 'inherit', font: 'inherit',
            opacity: !enabled ? 0.4 : index > activeStep ? 0.6 : 1 }}>
          {index < activeStep ? '✓ ' : `${index + 1}. `}{step}
        </button>;
      })}
    </div>
    <div id="core-source"><Card title="Your source videos">
      {sources.data?.map(s => <label key={s.id} style={{ display: 'block', margin: '8px 0' }}>
        <input type="checkbox" disabled={busy || Boolean(compilation)} checked={selected.includes(s.id)}
          onChange={e => setSelected(e.target.checked ? [...selected, s.id]
            : selected.filter(id => id !== s.id))} /> {s.filename}
      </label>)}
      <label>Add videos <input type="file" accept="video/*" multiple disabled={busy || Boolean(compilation)}
        onChange={async e => {
          const files = Array.from(e.target.files ?? []);
          setBusy(true); setError('');
          try {
            const added: string[] = [];
            for (const file of files) {
              const form = new FormData(); form.append('project_id', projectId); form.append('file', file);
              const src = await uploadWithProgress('/sources/upload', form, () => {}) as Source;
              added.push(src.id);
            }
            setSelected(current => [...current, ...added]); await sources.refresh();
          } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
          finally { setBusy(false); }
        }} />
      </label>
      {!compilation && selected.map(id => {
        const src = sources.data?.find(item => item.id === id);
        if (!src) return null;
        return <details key={src.id} style={{ margin: '10px 0' }}>
          <summary>Cut scenes in {src.filename} (optional)</summary>
          <p className="hint">Add ranges to exclude — intro, outro, ads or filler. Moments are never taken from a cut range.</p>
          <TimelineSectionEditor cuts={cuts[src.id] ?? []}
            onChange={next => setCuts(current => ({ ...current, [src.id]: next }))}
            sourceDurationS={src.duration_s} sourceId={src.id} />
        </details>;
      })}
      {!compilation && <p><label>Spoken language (ISO code) <input value={language}
        maxLength={10} onChange={e => setLanguage(e.target.value)} placeholder="hi" /></label></p>}
      {!compilation && <p><button disabled={busy || !selected.length} onClick={() => void prepare()}>
        {busy ? 'Working…' : 'Find funny moments'}</button></p>}
    </Card></div>
    {!!drafts.data?.length && <Card title="Previous compilations">
      {drafts.data.map(d => <p key={d.id}><button className="secondary" onClick={() => void openDraft(d)}>
        {d.label} · {d.status} · {d.moments.length} moments
      </button></p>)}
    </Card>}
    {message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}
    {(compilation?.status === 'draft' || compilation?.status === 'completed') &&
      <div id="core-arrange"><Card title="Arrange moments">
      <p>AI-assessed suggestions only. Listen to each clip before deciding. About five moments / 35 seconds is a guide, not a minimum.</p>
      <label>Core label <input value={label} maxLength={100} onChange={e => setLabel(e.target.value)} /></label>
      {moments.map((m, i) => {
        const option = suggestions.find(s => s.candidate_id === m.candidate_id);
        return <div key={m.candidate_id} style={{ borderTop: '1px solid #555', padding: 12 }}>
          <strong>{i + 1}. {option?.source_name}</strong> <span>{option?.text}</span>
          <p>{option?.reason}</p>
          {option && <video controls preload="metadata" style={{ width: '100%', maxWidth: 440 }}
            src={`${mediaUrl(`/sources/${option.source_id}/media/video`)}#t=${m.start_s},${m.end_s}`} />}
          <p><label>Start (s) <input type="number" step="0.1" min="0" value={m.start_s}
            onChange={e => setMoments(current => current.map((item, j) => j === i
              ? { ...item, start_s: Number(e.target.value) } : item))} /></label>{' '}
          <label>End (s) <input type="number" step="0.1" min="0" value={m.end_s}
            onChange={e => setMoments(current => current.map((item, j) => j === i
              ? { ...item, end_s: Number(e.target.value) } : item))} /></label></p>
          <button className="secondary" disabled={i === 0} onClick={() => setMoments(current => {
            const next = [...current]; [next[i - 1], next[i]] = [next[i], next[i - 1]]; return next;
          })}>↑ Move up</button>{' '}
          <button className="secondary" onClick={() => setMoments(current => current.filter((_, j) => j !== i))}>Remove</button>{' '}
          <label>Replace <select value="" onChange={e => {
            const candidate = suggestions.find(s => s.candidate_id === e.target.value);
            if (candidate) setMoments(current => current.map((item, j) => j === i
              ? { candidate_id: candidate.candidate_id, start_s: candidate.start_s, end_s: candidate.end_s } : item));
          }}><option value="">Choose another suggestion</option>
            {suggestions.filter(s => !picked.has(s.candidate_id)).map(s =>
              <option key={s.candidate_id} value={s.candidate_id}>{s.source_name} · {s.start_s.toFixed(1)}s · {s.text.slice(0, 60)}</option>)}
          </select></label>
        </div>;
      })}
      <p><label>Add suggestion <select value="" onChange={e => {
        const s = suggestions.find(item => item.candidate_id === e.target.value);
        if (s) setMoments(current => [...current, { candidate_id: s.candidate_id, start_s: s.start_s, end_s: s.end_s }]);
      }}><option value="">Choose a suggestion</option>{suggestions.filter(s => !picked.has(s.candidate_id)).map(s =>
        <option key={s.candidate_id} value={s.candidate_id}>{s.source_name} · {s.start_s.toFixed(1)}s · {s.text.slice(0, 60)}</option>)}
      </select></label></p>
      <button className="secondary" disabled={busy || !moments.length || total > 180}
        onClick={() => void saveDraft()}>Save arrangement</button>
    </Card></div>}
    {compilation && (compilation.status === 'draft' || compilation.status === 'completed') &&
      <div id="core-presentation"><Card title="Presentation and branding">
        <p>Drag the label and logo on the portrait preview, or enter their positions below. Changes to a finished video require a new render.</p>
        <p><label>Dialogue voice <select value={style.voice ?? 'caleb'}
          onChange={e => setStyle(s => ({ ...s, voice: e.target.value as CoreStyle['voice'] }))}>
          <option value="caleb">Caleb — convert all speakers (default)</option>
          <option value="original">Original source audio</option>
        </select></label></p>
        {style.voice !== 'original' && <p>Speech is separated and converted with the Caleb model. Music and effects are retained where separation allows; other voices also change. Rendering takes longer on CPU.</p>}
        <p><label>Video resolution <select value={style.resolution}
          onChange={e => setStyle(s => ({ ...s, resolution: e.target.value as CoreStyle['resolution'] }))}>
          <option value="720x1280">720 × 1280</option>
          <option value="1080x1920">1080 × 1920</option>
        </select></label>{' '}
        <label>Layout <select value={style.layout}
          onChange={e => setStyle(s => ({ ...s, layout: e.target.value as CoreStyle['layout'] }))}>
          <option value="centered_blur">Centered, blurred background</option>
          <option value="window_60">60% window, blurred background</option>
          <option value="full_bleed">Full bleed (crop to fill)</option>
          {style.layout === 'centered_black' &&
            <option value="centered_black">Centered, black space (legacy)</option>}
        </select></label></p>
        <div style={{ position: 'relative', width: 270, height: 480, background: '#000',
          overflow: 'hidden', margin: '12px 0', touchAction: 'none' }} aria-label="Core layout preview">
          {previewSource && <>
            {(style.layout === 'window_60' || style.layout === 'centered_blur') &&
              <video aria-hidden="true" muted preload="metadata"
                src={`${mediaUrl(`/sources/${previewSource.source_id}/media/video`)}#t=${moments[0].start_s}`}
                style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', filter: 'blur(10px)' }} />}
            <video muted preload="metadata" aria-label="Source preview"
              src={`${mediaUrl(`/sources/${previewSource.source_id}/media/video`)}#t=${moments[0].start_s}`}
              style={{ position: 'absolute', width: '100%', height: style.layout === 'window_60' ? '60%' : '100%',
                top: style.layout === 'window_60' ? '20%' : 0,
                objectFit: style.layout === 'window_60' || style.layout === 'full_bleed' ? 'cover' : 'contain' }} />
          </>}
          <div role="button" tabIndex={0} aria-label="Drag Core label" title="Drag label to position"
            onPointerDown={e => { dragging.current = 'label'; e.currentTarget.setPointerCapture(e.pointerId); }}
            onPointerMove={e => moveOverlay(e, 'label')}
            onPointerUp={() => { dragging.current = null; }}
            onKeyDown={e => nudgeOverlay(e, 'label')}
            style={{ position: 'absolute', left: `${style.label_x}%`, top: `${style.label_y}%`,
              transform: 'translate(-50%, -50%)', color: 'white', fontSize: 12, fontWeight: 800,
              textShadow: '1px 1px 2px black', cursor: 'grab', whiteSpace: 'nowrap', maxWidth: '100%' }}>
            {label}
          </div>
          {style.logo_enabled && branding.data?.url && <div role="button" tabIndex={0}
            aria-label="Drag channel logo" title="Drag logo to position"
            onPointerDown={e => { dragging.current = 'logo'; e.currentTarget.setPointerCapture(e.pointerId); }}
            onPointerMove={e => moveOverlay(e, 'logo')}
            onPointerUp={() => { dragging.current = null; }}
            onKeyDown={e => nudgeOverlay(e, 'logo')}
            style={{ position: 'absolute', left: `${style.logo_x}%`, top: `${style.logo_y}%`,
              width: `${style.logo_width}%`, cursor: 'grab', touchAction: 'none' }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={mediaUrl(branding.data.url)} alt="Channel logo" draggable={false}
              style={{ width: '100%', opacity: style.logo_opacity, pointerEvents: 'none' }} />
          </div>}
        </div>
        <div className="btn-row">
          <label>Label X (%) <input type="number" min="0" max="100" value={Math.round(style.label_x)}
            onChange={e => setStyle(s => ({ ...s, label_x: Number(e.target.value) }))} /></label>
          <label>Label Y (%) <input type="number" min="0" max="100" value={Math.round(style.label_y)}
            onChange={e => setStyle(s => ({ ...s, label_y: Number(e.target.value) }))} /></label>
        </div>
        <p><label><input type="checkbox" checked={style.logo_enabled}
          disabled={!branding.data?.exists} onChange={e => setStyle(s => ({ ...s, logo_enabled: e.target.checked }))} />
          Show channel logo</label>{!branding.data?.exists && <> — <Link href="/settings">Upload a logo in Branding</Link></>}</p>
        {style.logo_enabled && <div className="btn-row">
          <label>Logo X (%) <input type="number" min="0" max="100" value={Math.round(style.logo_x)}
            onChange={e => setStyle(s => ({ ...s, logo_x: Number(e.target.value) }))} /></label>
          <label>Logo Y (%) <input type="number" min="0" max="100" value={Math.round(style.logo_y)}
            onChange={e => setStyle(s => ({ ...s, logo_y: Number(e.target.value) }))} /></label>
          <label>Width (%) <input type="number" min="2" max="50" value={style.logo_width}
            onChange={e => setStyle(s => ({ ...s, logo_width: Number(e.target.value) }))} /></label>
          <label>Opacity <input type="number" min="0.05" max="1" step="0.05" value={style.logo_opacity}
            onChange={e => setStyle(s => ({ ...s, logo_opacity: Number(e.target.value) }))} /></label>
        </div>}
        {compilation.status === 'completed' && <p><button disabled={busy}
          onClick={() => void saveStyle()}>Save presentation for next render</button></p>}
      </Card></div>}
    {compilation?.status === 'draft' && <div id="core-create"><Card title="Create compilation">
      <p>Estimated length: {total.toFixed(1)} seconds including transitions.</p>
      <p>Rendering combines the moments, adds the Core label, channel logo and transition sound, then creates the thumbnail and AI metadata.</p>
      <button disabled={busy || !moments.length || total > 180} onClick={() => void saveAndRender()}>
        {busy ? 'Creating…' : 'Create Compilation'}</button>
    </Card></div>}
    {compilation && compilation.status !== 'draft' && <div id="core-status"><Card title="Compilation status">
      <p>{compilation.status}{compilation.error ? `: ${compilation.error}` : ''}</p>
      {compilation.status === 'completed' && <button className="secondary" disabled={busy}
        onClick={async () => {
          setBusy(true); setError('');
          try {
            await api(`/core/${compilation.id}`, { method: 'PUT', json: { label, moments, style } });
            setCompilation(await api<Compilation>(`/core/${compilation.id}/rerender`, { method: 'POST' }));
          }
          catch (e) { setError(e instanceof Error ? e.message : String(e)); }
          finally { setBusy(false); }
        }}>Create updated version with these settings</button>}
      {(compilation.status === 'failed' || compilation.status === 'cancelled') &&
        <button disabled={busy} onClick={async () => {
          setBusy(true); setError('');
          try { setCompilation(await api<Compilation>(`/core/${compilation.id}/retry`, { method: 'POST' })); }
          catch (e) { setError(e instanceof Error ? e.message : String(e)); }
          finally { setBusy(false); }
        }}>Retry render</button>}
      {compilation.status === 'completed' && compilation.short_id && <div id="core-finishing">
        <h3>Finishing steps</h3>
        {(['thumbnail', 'metadata'] as const).map(kind => {
          const step = compilation.steps?.[kind];
          return <div key={kind} style={{ marginBottom: 12 }}>
            <strong>{kind === 'thumbnail' ? 'Thumbnail' : 'AI title, description & tags'}</strong>
            {' · '}{step?.status?.toLowerCase() ?? 'not started'}
            {step?.error && <span role="alert"> — {step.error}</span>}
            {(!step || step.status === 'FAILED') && <button className="secondary" disabled={busy}
              onClick={() => void generateSidecar(kind)} style={{ marginLeft: 8 }}>
              {step ? 'Retry' : 'Generate'} {kind}
            </button>}
            {kind === 'thumbnail' && step?.status === 'COMPLETED' && <div>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={mediaUrl(`/shorts/${compilation.short_id}/media/thumbnail`)}
                alt="Generated Core thumbnail" style={{ width: 160, marginTop: 6 }} />
            </div>}
          </div>;
        })}
        {metadata.data?.title && <div>
          <strong>Suggested title:</strong> {metadata.data.title}<br />
          <strong>Description:</strong> {metadata.data.description}<br />
          <strong>Tags:</strong> {metadata.data.tags.join(', ')}
        </div>}
      </div>}
      {compilation.short_id && <div id="core-review"><Link href={`/shorts/${compilation.short_id}`}>
        {compilation.status === 'completed' ? 'Review finished Short' : 'View Short progress'}
      </Link></div>}
    </Card></div>}
  </>;
}
