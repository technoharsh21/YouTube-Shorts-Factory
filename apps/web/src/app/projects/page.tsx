'use client';

import Link from 'next/link';
import { useState } from 'react';
import { api, fmtClock, useApi } from '@/lib/api';
import {
  ActionButton,
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
} from '@/components/ui';

type Project = {
  id: string;
  name: string;
  status: string;
  storage_path: string;
  settings: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export default function ProjectsPage() {
  const { data, error, loading, refresh } = useApi<Project[]>('/projects/');
  const [name, setName] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);

  const projects = data ?? [];
  const canCreate = name.trim().length > 0;

  async function create() {
    setCreateError(null);
    try {
      // Backend ProjectCreate accepts only { name } (verified in routes.py /
      // schemas.py); the server picks the storage path itself.
      await api<Project>('/projects/', {
        method: 'POST',
        json: { name: name.trim() },
      });
      setName('');
      await refresh();
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <>
      <PageHeader
        title="Projects"
        subtitle="Each project holds its source videos, candidate runs, batches and shorts"
      />

      <Card title="New project">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (canCreate) void create();
          }}
        >
          <div className="field">
            <label htmlFor="project-name">Project name</label>
            <input
              id="project-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Podcast season 2"
              maxLength={200}
            />
            <div className="hint">
              1–200 characters. Storage layout is managed by the server under
              its media root.
            </div>
          </div>
          {createError ? <ErrorState error={{ message: createError }} /> : null}
          <ActionButton
            onClick={create}
            disabled={!canCreate}
            title={
              canCreate
                ? 'Create the project'
                : 'Enter a project name first — the name is required.'
            }
          >
            Create project
          </ActionButton>
        </form>
      </Card>

      <div className="section-gap">
        {loading && data === null ? (
          <Loading label="Loading projects…" />
        ) : error && data === null ? (
          <ErrorState error={error} onRetry={refresh} />
        ) : (
          <>
            {error ? <ErrorState error={error} onRetry={refresh} /> : null}
            {projects.length === 0 ? (
              <EmptyState
                title="No projects yet"
                hint="Create a project above, then import a local video file into it."
              />
            ) : (
              <div className="grid cols-2">
                {projects.map((p) => (
                  <Card key={p.id}>
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: 10,
                        alignItems: 'flex-start',
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <h2 style={{ margin: 0, fontSize: 'var(--text-lg)' }}>
                          <Link href={`/projects/${p.id}`} style={{ color: 'var(--text)' }}>
                            {p.name}
                          </Link>
                        </h2>
                        <p className="muted" style={{ margin: '6px 0 0', fontSize: 12 }}>
                          Created {fmtClock(p.created_at)}
                        </p>
                      </div>
                      <Badge status={p.status} />
                    </div>
                    <p className="muted-2 truncate" style={{ margin: '10px 0 12px', fontSize: 11 }} title={p.storage_path}>
                      <span className="mono">{p.storage_path}</span>
                    </p>
                    <div className="btn-row">
                      <Link className="btn" href={`/projects/${p.id}`}>
                        Open workspace
                      </Link>
                    </div>
                  </Card>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
