'use client';

import Link from 'next/link';
import { useState } from 'react';
import { api, useApi } from '@/lib/api';
import { Card, Loading, PageHeader } from '@/components/ui';
import Wizard from '@/components/wizard';
import CoreCreator from './core/client';

type ProjectInfo = {
  id: string;
  name?: string;
  project_type?: string;
  settings?: { project_type?: string; project_type_pending?: boolean };
};

export default function ProjectEntry({ projectId }: { projectId: string }) {
  const { data, loading, refresh } = useApi<ProjectInfo>(`/projects/${projectId}`);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  if (loading && !data) {
    return <Loading label="Loading project…" />;
  }

  const kind =
    data?.project_type !== undefined
      ? data.project_type
      : data?.settings?.project_type
      ? data.settings.project_type
      : data?.settings?.project_type_pending
      ? ''
      : 'shorts';

  if (kind === 'core') {
    return <CoreCreator projectId={projectId} />;
  }
  if (kind === 'shorts') {
    return <Wizard projectId={projectId} />;
  }

  async function selectType(type: 'core' | 'shorts') {
    setBusy(true);
    setError('');
    try {
      await api(`/projects/${projectId}/type`, {
        method: 'PATCH',
        json: { project_type: type },
      });
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title={data?.name || 'Choose Project Type'}
        subtitle="Select how you want to generate videos in this project. This cannot be changed later."
        actions={
          <Link className="secondary" href="/projects">
            ← All projects
          </Link>
        }
      />
      {error && (
        <Card>
          <p className="err">{error}</p>
        </Card>
      )}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
          gap: 16,
          marginTop: 12,
        }}
      >
        <Card title="Core Compilation">
          <p className="hint" style={{ marginBottom: 16 }}>
            Bulk upload videos, auto-discover 3–8s funny moments at your AI quota, and render Core compilations with black/buzz transitions.
          </p>
          <button disabled={busy} onClick={() => void selectType('core')}>
            {busy ? 'Saving…' : 'Use Core Compilation →'}
          </button>
        </Card>
        <Card title="Shorts / Recap (7-Step Wizard)">
          <p className="hint" style={{ marginBottom: 16 }}>
            Full 7-step Shorts &amp; episode recap workspace with AI narration, captions, and custom framing.
          </p>
          <button className="secondary" disabled={busy} onClick={() => void selectType('shorts')}>
            {busy ? 'Saving…' : 'Use Shorts / Recap →'}
          </button>
        </Card>
      </div>
    </>
  );
}
