'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { ApiError, api, fmtAgo, useApi } from '@/lib/api';
import {
  ActionButton,
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
} from '@/components/ui';
import { ConfirmProjectDelete } from '@/components/confirm-delete-modal';

/** Project card data — every count comes from the server (no fabrication). */
type ProjectSummary = {
  id: string;
  name: string;
  status: string;
  source_count: number;
  short_total: number;
  short_completed: number;
  short_awaiting_review: number;
  yt_scheduled: number;
  yt_published: number;
  created_at: string;
  updated_at: string;
};

type ProjectList = { projects: ProjectSummary[]; total: number };

type SortKey = 'updated' | 'created' | 'name';

export default function ProjectsPage() {
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');
  const [sort, setSort] = useState<SortKey>('updated');
  const [name, setName] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(
    null,
  );
  const [deleting, setDeleting] = useState<ProjectSummary | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Debounce search so typing doesn't hammer the API.
  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 300);
    return () => clearTimeout(t);
  }, [query]);

  const params = new URLSearchParams();
  if (debounced) params.set('q', debounced);
  params.set('sort', sort);
  const { data, error, loading, refresh } = useApi<ProjectList>(
    `/projects/summary?${params.toString()}`,
  );

  const projects = data?.projects ?? [];

  async function create() {
    setCreateError(null);
    try {
      await api('/projects/', { method: 'POST', json: { name: name.trim() } });
      setName('');
      await refresh();
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : String(e));
    }
  }

  async function rename() {
    if (!renaming) return;
    const next = renaming.value.trim();
    if (!next) return;
    setBusy(true);
    try {
      await api(`/projects/${renaming.id}`, {
        method: 'PATCH',
        json: { name: next },
      });
      setRenaming(null);
      await refresh();
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function confirmDelete(force: boolean = false) {
    if (!deleting) return;
    setDeleteError(null);
    setBusy(true);
    try {
      await api(`/projects/${deleting.id}${force ? '?force=true' : ''}`, { method: 'DELETE' });
      setDeleting(null);
      await refresh();
    } catch (e) {
      setDeleteError(
        e instanceof ApiError
          ? e.message
          : 'Delete failed. The project was left untouched.',
      );
    } finally {
      setBusy(false);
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
            if (name.trim()) void create();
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
              1–200 characters. Storage is managed by the server.
            </div>
          </div>
          {createError ? <ErrorState error={{ message: createError }} /> : null}
          <ActionButton
            onClick={create}
            disabled={!name.trim()}
            title={
              name.trim()
                ? 'Create the project'
                : 'Enter a project name first — the name is required.'
            }
          >
            Create project
          </ActionButton>
        </form>
      </Card>

      <div className="section-gap">
        <div className="toolbar-row">
          <input
            type="search"
            aria-label="Search projects by name"
            placeholder="Search projects…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select
            aria-label="Sort projects"
            value={sort}
            onChange={(e) => setSort(e.target.value as SortKey)}
          >
            <option value="updated">Recently updated</option>
            <option value="created">Recently created</option>
            <option value="name">Name (A–Z)</option>
          </select>
        </div>

        {loading && data === null ? (
          <Loading label="Loading projects…" />
        ) : error && data === null ? (
          <ErrorState error={error} onRetry={refresh} />
        ) : (
          <>
            {error ? <ErrorState error={error} onRetry={refresh} /> : null}
            {projects.length === 0 ? (
              debounced ? (
                <EmptyState
                  title="No projects match your search"
                  hint="Try a different word, or clear the search box."
                  action={
                    <button
                      type="button"
                      className="ghost"
                      onClick={() => setQuery('')}
                    >
                      Clear search
                    </button>
                  }
                />
              ) : (
                <EmptyState
                  title="Create your first project"
                  hint="A project keeps your source videos, generated Shorts and publishing history together."
                />
              )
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
                      <div style={{ minWidth: 0, flex: 1 }}>
                        {renaming?.id === p.id ? (
                          <div style={{ display: 'flex', gap: 8 }}>
                            <input
                              aria-label="New project name"
                              value={renaming.value}
                              autoFocus
                              maxLength={200}
                              onChange={(e) =>
                                setRenaming({ id: p.id, value: e.target.value })
                              }
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') void rename();
                                if (e.key === 'Escape') setRenaming(null);
                              }}
                            />
                            <ActionButton onClick={rename} disabled={busy || !renaming.value.trim()}>
                              Save
                            </ActionButton>
                            <button
                              type="button"
                              className="ghost"
                              onClick={() => setRenaming(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <>
                            <h2 style={{ margin: 0, fontSize: 'var(--text-lg)' }}>
                              <Link
                                href={`/projects/${p.id}`}
                                style={{ color: 'var(--text)' }}
                              >
                                {p.name}
                              </Link>
                            </h2>
                            <p
                              className="muted"
                              style={{ margin: '6px 0 0', fontSize: 12 }}
                            >
                              Updated {fmtAgo(p.updated_at)}
                            </p>
                          </>
                        )}
                      </div>
                      <Badge status={p.status} />
                    </div>

                    {/* Real counts only — every number from the server. */}
                    <div
                      className="count-line"
                      style={{
                        display: 'flex',
                        gap: 14,
                        flexWrap: 'wrap',
                        margin: '12px 0',
                        fontSize: 12,
                      }}
                    >
                      <span className="muted">
                        <strong style={{ color: 'var(--text)' }}>
                          {p.source_count}
                        </strong>{' '}
                        source{p.source_count === 1 ? '' : 's'}
                      </span>
                      <span className="muted">
                        <strong style={{ color: 'var(--text)' }}>
                          {p.short_total}
                        </strong>{' '}
                        short{p.short_total === 1 ? '' : 's'}
                      </span>
                      {p.short_completed > 0 ? (
                        <span className="muted">
                          <strong style={{ color: 'var(--text)' }}>
                            {p.short_completed}
                          </strong>{' '}
                          completed
                        </span>
                      ) : null}
                      {p.short_awaiting_review > 0 ? (
                        <span className="muted">
                          <strong style={{ color: 'var(--text)' }}>
                            {p.short_awaiting_review}
                          </strong>{' '}
                          awaiting review
                        </span>
                      ) : null}
                      {p.yt_scheduled > 0 ? (
                        <span className="muted">
                          <strong style={{ color: 'var(--text)' }}>
                            {p.yt_scheduled}
                          </strong>{' '}
                          scheduled
                        </span>
                      ) : null}
                      {p.yt_published > 0 ? (
                        <span className="muted">
                          <strong style={{ color: 'var(--text)' }}>
                            {p.yt_published}
                          </strong>{' '}
                          published
                        </span>
                      ) : null}
                    </div>

                    <div className="btn-row">
                      <Link className="btn" href={`/projects/${p.id}`}>
                        Open project
                      </Link>
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => setRenaming({ id: p.id, value: p.name })}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        className="danger"
                        onClick={() => {
                          setDeleteError(null);
                          setDeleting(p);
                        }}
                      >
                        Delete
                      </button>
                    </div>
                  </Card>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      {/* Explicit destructive confirmation — names exactly what goes away. */}
      <ConfirmProjectDelete
        project={deleting}
        error={deleteError}
        busy={busy}
        onCancel={() => {
          if (!busy) setDeleting(null);
        }}
        onConfirm={confirmDelete}
      />
    </>
  );
}
