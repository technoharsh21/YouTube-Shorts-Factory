'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { ApiError, api, fmtAgo, useApi } from '@/lib/api';
import {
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
  project_type?: string;
  source_count: number;
  short_total: number;
  short_completed: number;
  short_awaiting_review: number;
  created_at: string;
  updated_at: string;
};

type ProjectList = { projects: ProjectSummary[]; total: number };

type SortKey = 'updated' | 'created' | 'name';

export default function ProjectsPage() {
  const router = useRouter();
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');
  const [sort, setSort] = useState<SortKey>('updated');
  const [typeFilter, setTypeFilter] = useState<'all' | 'core' | 'shorts'>('all');
  const [name, setName] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(
    null,
  );
  const [renameError, setRenameError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<ProjectSummary | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const creatingRef = useRef(false);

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

  const projects = (data?.projects ?? []).filter((p) => {
    if (typeFilter === 'all') return true;
    return (p.project_type || 'shorts') === typeFilter;
  });

  async function create() {
    if (creatingRef.current || !name.trim()) return;
    creatingRef.current = true;
    setCreating(true);
    setCreateError(null);
    try {
      const project = await api<{ id: string }>('/projects/', {
        method: 'POST', json: { name: name.trim() },
      });
      setName('');
      router.push(`/projects/${encodeURIComponent(project.id)}`);
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : String(e));
    } finally {
      creatingRef.current = false;
      setCreating(false);
    }
  }

  async function rename() {
    if (!renaming) return;
    const next = renaming.value.trim();
    if (!next || busy) return;
    setRenameError(null);
    setBusy(true);
    try {
      await api(`/projects/${renaming.id}`, {
        method: 'PATCH',
        json: { name: next },
      });
      setRenaming(null);
      await refresh();
    } catch (e) {
      setRenameError(e instanceof Error ? e.message : String(e));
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
        subtitle="Keep your source videos and Shorts organized in one place."
      />

      <div className="projects-create"><Card>
        <div className="projects-create-intro">
          <h2>Start a new project</h2>
          <p className="muted">Name your project, then add a video to start making Shorts.</p>
        </div>
        <form
          className="projects-create-form"
          onSubmit={(e) => {
            e.preventDefault();
            void create();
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
              required
              autoComplete="off"
              aria-describedby="project-name-hint"
            />
            <div className="hint" id="project-name-hint">
              You can rename it later and choose the video mode next.
            </div>
          </div>
          <button type="submit" disabled={!name.trim() || creating}>
            {creating ? 'Creating project…' : 'Create project →'}
          </button>
          {createError ? <div className="projects-form-error"><ErrorState error={{ message: createError }} /></div> : null}
        </form>
      </Card></div>

      <section className="projects-library" aria-labelledby="projects-library-title">
        <div className="projects-library-heading">
          <div>
            <h2 id="projects-library-title">Your projects</h2>
            {data ? <p className="muted" aria-live="polite">{data.total} project{data.total === 1 ? '' : 's'}{debounced ? ' found' : ''}</p> : null}
          </div>
        </div>
        <div className="projects-toolbar">
          <input
            type="search"
            aria-label="Search projects by name"
            placeholder="Search projects…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select
            aria-label="Filter by project type"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value as 'all' | 'core' | 'shorts')}
          >
            <option value="all">All types</option>
            <option value="core">Core Compilation</option>
            <option value="shorts">Shorts / Recap</option>
          </select>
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
                  hint="Name your project above to get started. You’ll add a video next."
                />
              )
            ) : (
              <div className="projects-list">
                {projects.map((p) => (
                  <Card key={p.id}>
                    <div className="projects-card-head">
                      <div className="projects-card-title">
                        {renaming?.id === p.id ? (
                          <form className="projects-rename" onSubmit={(e) => { e.preventDefault(); void rename(); }}>
                            <input
                              aria-label="New project name"
                              value={renaming.value}
                              autoFocus
                              maxLength={200}
                              onChange={(e) =>
                                setRenaming({ id: p.id, value: e.target.value })
                              }
                              onKeyDown={(e) => {
                                if (e.key === 'Escape') { setRenaming(null); setRenameError(null); }
                              }}
                            />
                            <button type="submit" disabled={busy || !renaming.value.trim()}>
                              Save
                            </button>
                            <button
                              type="button"
                              className="ghost"
                              disabled={busy}
                              onClick={() => { setRenaming(null); setRenameError(null); }}
                            >
                              Cancel
                            </button>
                          </form>
                        ) : (
                          <>
                            <div className="projects-card-title-row">
                              <h3>
                                <Link href={`/projects/${p.id}`}>
                                  {p.name}
                                </Link>
                              </h3>
                              <span
                                className={`projects-type-pill ${
                                  p.project_type === 'core'
                                    ? 'core'
                                    : p.project_type === ''
                                    ? 'pending'
                                    : 'shorts'
                                }`}
                              >
                                {p.project_type === 'core'
                                  ? 'Core'
                                  : p.project_type === ''
                                  ? 'Choose Type'
                                  : 'Shorts / Recap'}
                              </span>
                            </div>
                            <p className="muted projects-updated">
                              Updated {fmtAgo(p.updated_at)}
                            </p>
                          </>
                        )}
                      </div>
                      <Badge status={p.status} />
                    </div>
                    {renaming?.id === p.id && renameError ? <ErrorState error={{ message: renameError }} /> : null}

                    {/* Real counts only — every number from the server. */}
                    <div className="projects-metrics">
                      <span className="muted">
                        <strong>{p.source_count}</strong>{' '}
                        source{p.source_count === 1 ? '' : 's'}
                      </span>
                      <span className="muted">
                        <strong>{p.short_total}</strong>{' '}
                        short{p.short_total === 1 ? '' : 's'}
                      </span>
                      {p.short_completed > 0 ? (
                        <span className="muted">
                          <strong>{p.short_completed}</strong>{' '}
                          completed
                        </span>
                      ) : null}
                      {p.short_awaiting_review > 0 ? (
                        <span className="muted">
                          <strong>{p.short_awaiting_review}</strong>{' '}
                          awaiting review
                        </span>
                      ) : null}
                    </div>

                    <div className="projects-card-actions">
                      <Link className="btn" href={`/projects/${p.id}`}>
                        {p.project_type === 'core'
                          ? 'Open Core Project →'
                          : p.project_type === ''
                          ? 'Choose Type →'
                          : 'Open Shorts Workspace →'}
                      </Link>
                      <button
                        type="button"
                        className="ghost"
                        onClick={() => { setRenameError(null); setRenaming({ id: p.id, value: p.name }); }}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        className="ghost projects-delete"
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
      </section>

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
