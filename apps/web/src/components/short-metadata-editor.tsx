'use client';

import { useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';

type Metadata = {
  title: string | null;
  description: string | null;
  tags: string[];
  title_suggestions: string[];
  state: string;
  job_state: string | null;
  error: string | null;
  provider: string | null;
  model: string | null;
};
const EMPTY_TAGS: string[] = [];

export function ShortMetadataEditor({ shortId, initialTitle = '', initialDescription = '', initialTags = EMPTY_TAGS }: {
  shortId: string;
  initialTitle?: string;
  initialDescription?: string;
  initialTags?: string[];
}) {
  const [title, setTitle] = useState(initialTitle);
  const [description, setDescription] = useState(initialDescription);
  const [tags, setTags] = useState(initialTags.join(', '));
  const [metadata, setMetadata] = useState<Metadata | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const edited = useRef(false);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const data = await api<Metadata>(`/shorts/${shortId}/metadata`);
        if (cancelled) return;
        setMetadata(data);
        if (!edited.current) {
          setTitle(data.title || initialTitle);
          setDescription(data.description || initialDescription);
          setTags((data.tags?.length ? data.tags : initialTags).join(', '));
        }
        if (data.state === 'queued' && [null, 'pending', 'running', 'retrying'].includes(data.job_state)) {
          timer = setTimeout(load, 2500);
        } else if (data.state === 'error') {
          setError(data.error || 'Could not generate video details.');
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Could not load video details.');
      }
    };
    void load();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [shortId, refresh, initialTitle, initialDescription, initialTags]);

  async function generate() {
    setBusy(true); setError(''); setMessage('');
    try {
      await api(`/shorts/${shortId}/metadata/generate`, { method: 'POST' });
      edited.current = false;
      setRefresh((value) => value + 1);
    } catch (err) { setError(err instanceof Error ? err.message : 'Generation failed.'); }
    finally { setBusy(false); }
  }

  async function save() {
    setBusy(true); setError(''); setMessage('');
    try {
      await api(`/shorts/${shortId}/metadata`, {
        method: 'PUT',
        json: { title: title.trim(), description: description.trim(),
          tags: tags.split(',').map((tag) => tag.trim()).filter(Boolean) },
      });
      setMessage('Video details saved.');
    } catch (err) { setError(err instanceof Error ? err.message : 'Save failed.'); }
    finally { setBusy(false); }
  }

  return <section className="review-metadata">
    <div className="review-metadata-header">
      <div><span className="review-eyebrow">VIDEO DETAILS</span><h3>Make it yours</h3><p>Give your Short a title and description, or start with an AI draft.</p></div>
      <button type="button" className="btn secondary sm" onClick={() => void generate()} disabled={busy || metadata?.state === 'queued'}>
        {metadata?.state === 'queued' ? 'Generating AI Draft…' : '✨ Generate with AI'}
      </button>
    </div>
    <div className="review-fields">
      {!!metadata?.title_suggestions?.length && <div>
        <span>AI title suggestions {metadata.provider && `· ${metadata.provider}${metadata.model ? ` / ${metadata.model}` : ''}`}</span>
        {metadata.title_suggestions.map((suggestion, index) => <div key={`${index}-${suggestion}`}>
          {index === 0 && <small>Matches your style</small>}
          {index === 3 && <small>More engaging</small>}
          <button type="button" className="btn secondary sm" onClick={() => { edited.current = true; setTitle(suggestion); }}>{suggestion}</button>
        </div>)}
      </div>}
      <label><span>Title <small>{title.length}/100</small></span><input value={title} maxLength={100} placeholder="Give your Short a title" onChange={(e) => { edited.current = true; setTitle(e.target.value); }} /></label>
      <label><span>Description <small>{description.length}/5000</small></span><textarea value={description} maxLength={5000} rows={5} placeholder="Tell viewers what this Short is about" onChange={(e) => { edited.current = true; setDescription(e.target.value); }} /></label>
      <label><span>Tags <small>comma-separated</small></span><input value={tags} placeholder="Add relevant tags" onChange={(e) => { edited.current = true; setTags(e.target.value); }} /></label>
      <div className="review-save"><button type="button" onClick={() => void save()} disabled={busy}>{busy ? 'Saving…' : 'Save video details'}</button></div>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert" style={{ color: 'var(--err)' }}>{error}</p>}
    </div>
  </section>;
}
