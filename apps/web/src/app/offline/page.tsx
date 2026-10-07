'use client';

import { useState } from 'react';
import { api, useApi, usePolling } from '@/lib/api';
import {
  ActionButton,
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  Success,
  humanize,
} from '@/components/ui';

/* ── backend response shapes (mirrors offline_routes.py) ────────────────── */

type Project = { id: string; name: string };

type Source = { id: string; project_id: string; filename: string; status: string };

type CandidateRun = {
  id: string;
  project_id: string;
  source_id: string;
  source_sha256: string;
  requirements: Record<string, unknown>;
  requirements_fingerprint: string;
  status: string;
  counts: Record<string, unknown>;
  error: string | null;
  created_at: string;
  updated_at: string;
};

type OfflineJob = {
  id: string;
  project_id: string;
  run_id: string;
  source_sha256: string;
  job_type: string;
  prompt_id: string;
  prompt_version: number;
  provider: string;
  model: string;
  candidate_ids: string[];
  status: string;
  request_summary: Record<string, unknown>;
  result: Record<string, unknown> | null;
  provenance: Record<string, unknown> | null;
  package_path: string | null;
  package_sha256: string | null;
  result_package_path: string | null;
  result_package_sha256: string | null;
  failure_reason: string | null;
  error_kind: string | null;
  created_at: string;
  updated_at: string;
};

type ExportResponse = {
  offline_job_id: string;
  package_id: string;
  package_path: string;
  package_sha256: string;
  package_size: number;
  candidate_count: number;
  manifest: Record<string, unknown>;
};

type ImportResponse = {
  success: boolean;
  offline_job_id: string;
  package_id: string;
  candidates_updated: number;
  narration_scripts_created: number;
  provenance: Record<string, unknown>;
  validation_errors: string[];
  warnings: string[];
};

type PackageInspect = {
  package_type: string;
  schema_version: number;
  package_id: string;
  job_id: string;
  project_id: string;
  source_sha256: string;
  created_at: string;
  app_version: string;
  required_pipeline_stage: string;
  prompt_id: string;
  prompt_version: number;
  provider: Record<string, unknown> | null;
  file_count: number;
  total_size: number;
  files: Record<string, unknown>[];
  archive_valid: boolean;
  error: string | null;
};

/** Offline job statuses are lowercase and mostly absent from the shared
 *  tone table — map them onto known tone keys, keep human-readable labels. */
const STATUS_TONE: Record<string, string> = {
  created: 'QUEUED',
  exported: 'SCHEDULED',
  processing: 'PROCESSING',
  result_ready: 'PENDING_REVIEW',
  imported: 'DONE',
  failed: 'FAILED',
  cancelled: 'CANCELLED',
};

/** Server-side work only happens in these states; the rest wait on a
 *  human with a USB drive (exported / result_ready) or are terminal. */
const jobsAreLive = (jobs: OfflineJob[]) =>
  jobs.some((j) => j.status === 'created' || j.status === 'processing');

/* ── step labels (text only — no icons needed) ────────────────────────── */

const HOW_IT_WORKS = [
  ['Computer A — export', 'Select a completed candidate run and export an offline AI package. The package is saved to a known path and its fingerprint is shown.'],
  ['Transfer', 'Copy the package file to a USB drive and move it to Computer B (the offline AI workstation).'],
  ['Computer B — process', 'Use the ssf-ai-worker CLI on the offline computer to process the package and produce results.'],
  ['Transfer', 'Copy the result package back to Computer A via USB.'],
  ['Computer A — import', 'Point the import form at the result package on this computer. The pipeline applies the results automatically.'],
];

/* ── page ──────────────────────────────────────────────────────────────── */

export default function OfflinePage() {
  const { data: projects, error: projError, loading: projLoading, refresh: refreshProj } =
    useApi<Project[]>('/projects/');

  const [selectedProject, setSelectedProject] = useState<string>('');
  const [selectedSource, setSelectedSource] = useState('');
  const [exportRunId, setExportRunId] = useState('');
  const [exportJobType, setExportJobType] = useState('evaluate');
  const [exportResult, setExportResult] = useState<ExportResponse | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const [importPath, setImportPath] = useState('');
  const [importJobId, setImportJobId] = useState('');
  const [importResult, setImportResult] = useState<ImportResponse | null>(null);
  const [importError, setImportError] = useState<string | null>(null);

  const [inspectResult, setInspectResult] = useState<PackageInspect | null>(null);
  const [inspectError, setInspectError] = useState<string | null>(null);

  const { data: sources, error: sourcesError, loading: sourcesLoading, refresh: refreshSources } =
    useApi<Source[]>(
      selectedProject ? `/sources/project/${selectedProject}` : null,
    );

  // Candidate runs live per source: GET /sources/{source_id}/candidate-runs
  const { data: runs, error: runsError, loading: runsLoading, refresh: refreshRuns } =
    useApi<CandidateRun[]>(
      selectedSource ? `/sources/${selectedSource}/candidate-runs` : null,
    );

  const { data: offlineJobs, error: jobsError, loading: jobsLoading, refresh: refreshJobs } =
    usePolling<OfflineJob[]>(
      selectedProject
        ? `/projects/${selectedProject}/offline/jobs`
        : null,
      jobsAreLive,
      3000,
    );

  const handleProjectChange = (pid: string) => {
    setSelectedProject(pid);
    setSelectedSource('');
    setExportRunId('');
    setExportResult(null);
    setExportError(null);
    setImportPath('');
    setImportJobId('');
    setImportResult(null);
    setImportError(null);
    setInspectResult(null);
    setInspectError(null);
  };

  const handleExport = async () => {
    if (!selectedProject || !exportRunId) return;
    setExportError(null);
    setExportResult(null);
    try {
      const res = await api<ExportResponse>(
        `/projects/${selectedProject}/offline/export`,
        {
          method: 'POST',
          json: {
            run_id: exportRunId,
            job_type: exportJobType,
            provider: '',
            model: '',
          },
        },
      );
      setExportResult(res);
    } catch (e) {
      setExportError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleImport = async () => {
    if (!selectedProject || !importJobId || !importPath) return;
    setImportError(null);
    setImportResult(null);
    try {
      const res = await api<ImportResponse>(
        `/projects/${selectedProject}/offline/import`,
        {
          method: 'POST',
          json: {
            offline_job_id: importJobId,
            result_package_path: importPath,
          },
        },
      );
      setImportResult(res);
    } catch (e) {
      setImportError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleInspect = async () => {
    if (!importPath) return;
    setInspectError(null);
    setInspectResult(null);
    try {
      const res = await api<PackageInspect>(
        `/offline/packages/inspect?path=${encodeURIComponent(importPath)}`,
      );
      setInspectResult(res);
    } catch (e) {
      setInspectError(e instanceof Error ? e.message : String(e));
    }
  };

  const projectList = projects ?? [];

  return (
    <>
      <PageHeader
        title="Offline AI"
        subtitle="Transfer work between air-gapped computers using encrypted packages"
      />

      <Card title="How it works">
        <ol className="steps">
          {HOW_IT_WORKS.map(([label, desc]) => (
            <li key={label}>
              <span className="todo">{label}</span>
              <span className="muted"> — {desc}</span>
            </li>
          ))}
        </ol>
      </Card>

      {/* project picker */}
      <div className="section-gap">
        <Card title="Project">
          {projLoading && projects === null ? (
            <Loading label="Loading projects…" />
          ) : projError && projects === null ? (
            <ErrorState error={projError} onRetry={refreshProj} />
          ) : (
            <div className="field" style={{ maxWidth: 340 }}>
              <label htmlFor="proj-select">Select project</label>
              <select
                id="proj-select"
                value={selectedProject}
                onChange={(e) => handleProjectChange(e.target.value)}
              >
                <option value="">— choose a project —</option>
                {projectList.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </Card>
      </div>

      {!selectedProject && (
        <div className="section-gap">
          <EmptyState
            title="Select a project to continue"
            hint="Choose a project above to export, import, or inspect offline packages."
          />
        </div>
      )}

      {selectedProject && (
        <>
          <div className="section-gap grid cols-2">
            {/* Export */}
            <Card title="Export">
              <div className="field">
                <label htmlFor="source-select">Source video</label>
                <select
                  id="source-select"
                  value={selectedSource}
                  onChange={(e) => {
                    setSelectedSource(e.target.value);
                    setExportRunId('');
                    setExportResult(null);
                    setExportError(null);
                  }}
                >
                  <option value="">— choose a source —</option>
                  {(sources ?? []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.filename}
                    </option>
                  ))}
                </select>
                {sourcesLoading && sources === null && (
                  <span className="muted" style={{ fontSize: 12 }}>Loading sources…</span>
                )}
                {sourcesError && sources === null && (
                  <ErrorState error={sourcesError} onRetry={refreshSources} />
                )}
              </div>

              <div className="field">
                <label htmlFor="run-select">Candidate run</label>
                <select
                  id="run-select"
                  value={exportRunId}
                  onChange={(e) => {
                    setExportRunId(e.target.value);
                    setExportResult(null);
                    setExportError(null);
                  }}
                >
                  <option value="">— choose a run —</option>
                  {(runs ?? []).map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.id.slice(0, 8)}… — {humanize(r.status)} —{' '}
                      {r.created_at
                        ? new Date(r.created_at).toLocaleDateString()
                        : ''}
                    </option>
                  ))}
                </select>
                {runsLoading && runs === null && (
                  <span className="muted" style={{ fontSize: 12 }}>Loading runs…</span>
                )}
                {runsError && runs === null && (
                  <ErrorState error={runsError} onRetry={refreshRuns} />
                )}
              </div>

              <div className="field">
                <label htmlFor="job-type">Job type</label>
                <select
                  id="job-type"
                  value={exportJobType}
                  onChange={(e) => setExportJobType(e.target.value)}
                >
                  <option value="evaluate">Evaluate (select best candidates)</option>
                  <option value="narrate">Narrate (generate voice-over scripts)</option>
                </select>
              </div>

              {exportError && (
                <div className="error-box" style={{ marginBottom: 12 }}>
                  {exportError}
                </div>
              )}

              {exportResult && (
                <Success>
                  Package created — copy it to the offline workstation.
                </Success>
              )}

              <div style={{ marginTop: 12 }}>
                <ActionButton
                  disabled={!exportRunId}
                  title={
                    !exportRunId
                      ? 'Select a candidate run above to enable export'
                      : undefined
                  }
                  onClick={handleExport}
                >
                  Export package
                </ActionButton>
              </div>

              {exportResult && (
                <dl className="kv" style={{ marginTop: 12 }}>
                  <dt>Job ID</dt>
                  <dd className="mono">{exportResult.offline_job_id}</dd>
                  <dt>Package ID</dt>
                  <dd className="mono">{exportResult.package_id || '(pending)'}</dd>
                  <dt>Package path</dt>
                  <dd className="mono">{exportResult.package_path || '(pending)'}</dd>
                  <dt>SHA-256</dt>
                  <dd className="mono" style={{ fontSize: 11 }}>
                    {exportResult.package_sha256 || '(pending)'}
                  </dd>
                  <dt>Candidates</dt>
                  <dd>{exportResult.candidate_count}</dd>
                </dl>
              )}
            </Card>

            {/* Import */}
            <Card title="Import results">
              <div className="field">
                <label htmlFor="import-path">
                  Result package path (on this computer)
                </label>
                <input
                  id="import-path"
                  type="text"
                  placeholder="/path/to/ai_result_…zip"
                  value={importPath}
                  onChange={(e) => {
                    setImportPath(e.target.value);
                    setInspectResult(null);
                    setInspectError(null);
                    setImportResult(null);
                    setImportError(null);
                  }}
                />
              </div>

              <div className="field">
                <label htmlFor="import-job-id">Offline job ID to attach results to</label>
                <select
                  id="import-job-id"
                  value={importJobId}
                  onChange={(e) => {
                    setImportJobId(e.target.value);
                    setImportResult(null);
                    setImportError(null);
                  }}
                >
                  <option value="">— choose a job —</option>
                  {(offlineJobs ?? []).map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.id.slice(0, 8)}… — {humanize(j.job_type)} —{' '}
                      {humanize(j.status)}
                    </option>
                  ))}
                </select>
                {jobsLoading && offlineJobs === null && (
                  <span className="muted" style={{ fontSize: 12 }}>Loading jobs…</span>
                )}
                {jobsError && offlineJobs === null && (
                  <ErrorState error={jobsError} onRetry={refreshJobs} />
                )}
              </div>

              <div className="btn-row" style={{ marginBottom: 12 }}>
                <ActionButton
                  disabled={!importPath}
                  title={!importPath ? 'Enter a package path to inspect' : undefined}
                  onClick={handleInspect}
                >
                  Inspect package
                </ActionButton>
                <ActionButton
                  disabled={!importJobId || !importPath}
                  title={
                    !importJobId
                      ? 'Select a job above to enable import'
                      : !importPath
                        ? 'Enter a package path above to enable import'
                        : undefined
                  }
                  onClick={handleImport}
                >
                  Import results
                </ActionButton>
              </div>

              {inspectError && (
                <div className="error-box" style={{ marginBottom: 12 }}>
                  Inspect failed: {inspectError}
                </div>
              )}
              {inspectResult && (
                <>
                  <Success>
                    {inspectResult.error
                      ? `Package failed validation: ${inspectResult.error}`
                      : inspectResult.archive_valid
                        ? 'Archive is valid — manifest parsed cleanly.'
                        : 'Manifest parsed, but the archive did not fully validate.'}
                  </Success>
                  <dl className="kv" style={{ marginTop: 12 }}>
                    <dt>Package ID</dt>
                    <dd className="mono">{inspectResult.package_id || '—'}</dd>
                    <dt>Job ID</dt>
                    <dd className="mono">{inspectResult.job_id || '—'}</dd>
                    <dt>Pipeline stage</dt>
                    <dd>{inspectResult.required_pipeline_stage || '—'}</dd>
                    <dt>Files</dt>
                    <dd>{inspectResult.file_count}</dd>
                    <dt>Total size</dt>
                    <dd>
                      {inspectResult.total_size
                        ? `${(inspectResult.total_size / 1024).toFixed(1)} KB`
                        : '—'}
                    </dd>
                  </dl>
                </>
              )}

              {importError && (
                <div className="error-box" style={{ marginTop: 12 }}>
                  {importError}
                </div>
              )}
              {importResult && (
                <div style={{ marginTop: 12 }}>
                  <Success>
                    {importResult.success
                      ? <>Import accepted for job{' '}
                          <span className="mono">
                            {importResult.offline_job_id.slice(0, 8)}…
                          </span>{' '}
                          — the worker validates and applies the package
                          asynchronously; watch the offline job list for the
                          final status.</>
                      : 'Import was rejected.'}
                    {importResult.validation_errors.length > 0 && (
                      <div style={{ marginTop: 4, fontSize: 12 }}>
                        Validation errors:{' '}
                        {importResult.validation_errors.join('; ')}
                      </div>
                    )}
                    {importResult.warnings.length > 0 && (
                      <div style={{ marginTop: 4, fontSize: 12 }}>
                        Warnings: {importResult.warnings.join('; ')}
                      </div>
                    )}
                  </Success>
                </div>
              )}
            </Card>
          </div>

          {/* Offline jobs list */}
          <div className="section-gap">
            <Card
              title="Offline jobs"
              actions={
                <button className="secondary" onClick={() => void refreshJobs()}>
                  Refresh
                </button>
              }
            >
              {jobsLoading && offlineJobs === null ? (
                <Loading label="Loading offline jobs…" />
              ) : jobsError && offlineJobs === null ? (
                <ErrorState error={jobsError} onRetry={refreshJobs} />
              ) : !offlineJobs || offlineJobs.length === 0 ? (
                <EmptyState
                  title="No offline jobs for this project"
                  hint="Run an export to create the first offline job."
                />
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Type</th>
                      <th>Status</th>
                      <th>Candidates</th>
                      <th>Package SHA-256</th>
                      <th>Result path</th>
                      <th>Created</th>
                      <th>Updated</th>
                      <th>Failure</th>
                    </tr>
                  </thead>
                  <tbody>
                    {offlineJobs.map((j) => (
                      <tr key={j.id}>
                        <td className="mono" title={j.id}>
                          {j.id.slice(0, 8)}…
                        </td>
                        <td>{humanize(j.job_type)}</td>
                        <td>
                          <Badge
                            status={STATUS_TONE[j.status] ?? j.status}
                            label={humanize(j.status)}
                          />
                          {j.status === 'exported' || j.status === 'result_ready' ? (
                            <div
                              className="muted"
                              style={{ fontSize: 11 }}
                              title="Enter the offline job ID in the Import form"
                            >
                              ready for import
                            </div>
                          ) : null}
                        </td>
                        <td>{j.candidate_ids.length}</td>
                        <td
                          className="mono muted"
                          style={{ fontSize: 11, maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                          title={j.package_sha256 ?? undefined}
                        >
                          {j.package_sha256 ? `${j.package_sha256.slice(0, 12)}…` : '—'}
                        </td>
                        <td
                          className="mono muted"
                          style={{ fontSize: 11, maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                          title={j.result_package_path ?? undefined}
                        >
                          {j.result_package_path || '—'}
                        </td>
                        <td className="muted">
                          {j.created_at
                            ? new Date(j.created_at).toLocaleString(undefined, {
                                month: 'short',
                                day: 'numeric',
                                hour: '2-digit',
                                minute: '2-digit',
                              })
                            : '—'}
                        </td>
                        <td className="muted">
                          {j.updated_at
                            ? new Date(j.updated_at).toLocaleString(undefined, {
                                month: 'short',
                                day: 'numeric',
                                hour: '2-digit',
                                minute: '2-digit',
                              })
                            : '—'}
                        </td>
                        <td
                          className="muted"
                          style={{ maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                          title={j.failure_reason ?? undefined}
                        >
                          {j.failure_reason || '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          </div>
        </>
      )}
    </>
  );
}
