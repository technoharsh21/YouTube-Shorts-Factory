'use client';

import { useState, type ReactNode } from 'react';
import { uploadWithProgress, useApi } from '@/lib/api';
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  KV,
  Loading,
  PageHeader,
  Stat,
  humanize,
} from '@/components/ui';

/* ── backend response shapes (mirrors ai_routes.py) ───────────────────── */

type ProviderInfo = {
  name: string;
  type: string; // "llm" | "vlm" | ""
  model: string;
  capabilities: string[];
  enabled: boolean;
  health: string;
  priority: number;
  task_overrides: Record<string, string>;
};

type ModelInfo = {
  provider: string;
  model: string;
  type: string;
  capabilities: string[];
  priority: number;
  enabled: boolean;
  cost_input: number | null;
  cost_output: number | null;
};

type HealthStatus = {
  provider: string;
  health: string;
  is_healthy: boolean;
  is_degraded: boolean;
  is_unavailable: boolean;
};

type RoutingConfig = {
  fallback_enabled: boolean;
  max_retries: number;
  retry_backoff_base: number;
  routing_version: string;
  task_overrides: Record<string, Record<string, string>>;
  default_llm_provider: string;
  default_llm_model: string;
  default_vlm_provider: string;
  default_vlm_model: string;
};

/** task name → required capability list (GET /ai/tasks). */
type TaskMap = Record<string, string[]>;

type FetchState<T> = {
  data: T | null;
  error: { message: string } | null;
  loading: boolean;
  refresh: () => Promise<void>;
};

/* ── per-card fetch wrapper: one endpoint failing never blanks the page ─ */

function FetchCard<T>({
  title,
  state,
  emptyWhen,
  empty,
  children,
}: {
  title: string;
  state: FetchState<T>;
  emptyWhen?: (data: T) => boolean;
  empty?: { title: string; hint: ReactNode };
  children: (data: T) => ReactNode;
}) {
  if (state.loading && state.data === null) {
    return (
      <Card title={title}>
        <Loading />
      </Card>
    );
  }
  if (state.data === null) {
    return (
      <Card title={title}>
        <ErrorState error={state.error ?? { message: 'No data.' }} onRetry={() => void state.refresh()} />
      </Card>
    );
  }
  if (emptyWhen && emptyWhen(state.data) && empty) {
    return (
      <Card title={title}>
        <EmptyState title={empty.title} hint={empty.hint} />
      </Card>
    );
  }
  return <Card title={title}>{children(state.data)}</Card>;
}

function CapChips({ caps }: { caps: string[] }) {
  if (caps.length === 0) return <span className="muted">—</span>;
  return (
    <span className="btn-row" style={{ display: 'inline-flex' }}>
      {caps.map((c) => (
        <span key={c} className="badge muted">
          {humanize(c)}
        </span>
      ))}
    </span>
  );
}

/** Health lookup: /ai/providers prefixes VLM entries with "vlm-",
 *  /ai/health does not — try both spellings. */
function healthFor(
  healthMap: Map<string, string>,
  name: string,
): string | undefined {
  return (
    healthMap.get(name) ??
    healthMap.get(name.replace(/^vlm-/, '')) ??
    healthMap.get(`vlm-${name}`)
  );
}

const capsSatisfied = (
  required: string[],
  available: string[],
): boolean => required.every((c) => available.includes(c));

/* ── narration voices (installed + user-uploaded Piper models) ─────────── */

type VoiceRow = {
  id: string;
  label: string;
  is_default: boolean;
  language?: string;
  quality?: string;
};

function VoicesCard() {
  const voices = useApi<VoiceRow[]>('/render/voices');
  const [modelFile, setModelFile] = useState<File | null>(null);
  const [sidecarFile, setSidecarFile] = useState<File | null>(null);
  const [replace, setReplace] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function upload() {
    if (!modelFile) return;
    setBusy(true);
    setError(null);
    setDone(null);
    const form = new FormData();
    form.append('model_file', modelFile, modelFile.name);
    if (sidecarFile) form.append('config_file', sidecarFile, sidecarFile.name);
    try {
      await uploadWithProgress(
        `/render/voices${replace ? '?replace=true' : ''}`,
        form,
        (sent, total) =>
          setProgress(`${Math.round((sent / Math.max(total, 1)) * 100)}%`),
      );
      setDone(`Voice installed from ${modelFile.name}.`);
      setModelFile(null);
      setSidecarFile(null);
      setProgress(null);
      void voices.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Upload failed.');
      setProgress(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Narration voices">
      {voices.loading && voices.data === null ? <Loading /> : null}
      {voices.error && voices.data === null ? (
        <ErrorState error={voices.error} onRetry={() => void voices.refresh()} />
      ) : null}
      {voices.data && (
        <>
          <table>
            <thead>
              <tr>
                <th>Voice</th>
                <th>Id</th>
                <th>Language</th>
                <th>Quality</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {voices.data.map((v) => (
                <tr key={v.id}>
                  <td>{v.label}</td>
                  <td className="mono">{v.id}</td>
                  <td>{v.language ? v.language.toUpperCase() : '—'}</td>
                  <td>{v.quality ? humanize(v.quality) : '—'}</td>
                  <td>
                    {v.is_default ? (
                      <Badge status="READY" label="Server default" />
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div style={{ marginTop: 12 }}>
            <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
              Add a Piper voice (*.onnx model + its matching *.onnx.json
              sidecar — e.g. any voice from the Piper voice gallery). It
              appears in every generation form immediately.
            </div>
            <div className="btn-row" style={{ flexWrap: 'wrap', gap: 8 }}>
              <input type="file" accept=".onnx"
                aria-label="Piper voice model (.onnx)"
                onChange={(e) => setModelFile(e.target.files?.[0] ?? null)} />
              <input type="file" accept=".json"
                aria-label="Voice config sidecar (.onnx.json)"
                onChange={(e) => setSidecarFile(e.target.files?.[0] ?? null)} />
              <label className="muted" style={{ alignSelf: 'center', fontSize: 12 }}>
                <input type="checkbox" checked={replace}
                  onChange={(e) => setReplace(e.target.checked)} />{' '}
                replace existing
              </label>
              <button onClick={() => void upload()}
                disabled={busy || !modelFile}>
                {busy ? `Adding…${progress ? ` ${progress}` : ''}` : 'Add voice'}
              </button>
            </div>
            {error && (
              <div style={{ color: 'var(--err)', marginTop: 8, fontSize: 13 }}>
                {error}
              </div>
            )}
            {done && (
              <div className="muted" style={{ marginTop: 8, fontSize: 13 }}>
                {done}
              </div>
            )}
          </div>
        </>
      )}
    </Card>
  );
}

export default function AiPage() {
  const providers = useApi<ProviderInfo[]>('/ai/providers');
  const models = useApi<ModelInfo[]>('/ai/models');
  const health = useApi<HealthStatus[]>('/ai/health');
  const config = useApi<RoutingConfig>('/ai/config');
  const tasks = useApi<TaskMap>('/ai/tasks');

  const refreshAll = () => {
    void providers.refresh();
    void models.refresh();
    void health.refresh();
    void config.refresh();
    void tasks.refresh();
  };

  const providerList = providers.data ?? [];
  const healthMap = new Map((health.data ?? []).map((h) => [h.provider, h.health]));
  const modelList = models.data ?? [];
  const healthyCount = (health.data ?? []).filter((h) => h.is_healthy).length;
  const taskMap = tasks.data ?? {};

  const envHint = (
    <>
      Providers come from environment configuration on the backend:{' '}
      <span className="mono">SSF_AI_PROVIDER</span> /{' '}
      <span className="mono">SSF_AI_MODEL</span> for the text LLM and{' '}
      <span className="mono">SSF_VLM_ENABLED</span> /{' '}
      <span className="mono">SSF_VLM_PROVIDER</span> /{' '}
      <span className="mono">SSF_VLM_MODEL</span> for vision. API keys stay
      server-side and are never returned by the API.
    </>
  );

  return (
    <>
      <PageHeader
        title="AI and Models"
        subtitle="Provider routing, model registry and health — read-only, never shows secrets"
        actions={
          <button className="secondary" onClick={refreshAll}>
            Refresh
          </button>
        }
      />

      <div className="grid stats">
        <Stat value={providerList.length} label="Configured providers" />
        <Stat
          value={health.data ? `${healthyCount}/${health.data.length}` : '—'}
          label="Providers healthy"
          tone={
            health.data && health.data.some((h) => h.is_unavailable)
              ? 'err'
              : health.data && health.data.some((h) => h.is_degraded)
                ? 'warn'
                : undefined
          }
        />
        <Stat value={modelList.length} label="Registered models" />
        <Stat value={Object.keys(taskMap).length} label="Routed tasks" />
      </div>

      <div className="section-gap">
        <FetchCard
          title="Providers"
          state={providers}
          emptyWhen={(d) => d.length === 0}
          empty={{
            title: 'No AI providers configured',
            hint: envHint,
          }}
        >
          {(data) => (
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Type</th>
                  <th>Default model</th>
                  <th>Capabilities</th>
                  <th>Health</th>
                  <th>Priority</th>
                  <th>Enabled</th>
                </tr>
              </thead>
              <tbody>
                {data.map((p) => (
                  <tr key={`${p.type}:${p.name}`}>
                    <td>{p.name}</td>
                    <td>{p.type ? humanize(p.type) : '—'}</td>
                    <td className="mono">{p.model || '—'}</td>
                    <td>
                      <CapChips caps={p.capabilities} />
                    </td>
                    <td>
                      <Badge
                        status={healthFor(healthMap, p.name) ?? p.health}
                      />
                    </td>
                    <td className="mono">{p.priority}</td>
                    <td>
                      <Badge
                        status={p.enabled ? 'READY' : 'DISABLED'}
                        label={p.enabled ? 'Enabled' : 'Disabled'}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </FetchCard>

        <FetchCard
          title="Models"
          state={models}
          emptyWhen={(d) => d.length === 0}
          empty={{
            title: 'No models registered',
            hint: envHint,
          }}
        >
          {(data) => (
            <table>
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Model</th>
                  <th>Type</th>
                  <th>Capabilities</th>
                  <th>Priority</th>
                  <th>Enabled</th>
                  <th>Cost (in / out)</th>
                </tr>
              </thead>
              <tbody>
                {data.map((m) => (
                  <tr key={`${m.provider}:${m.model}`}>
                    <td>{m.provider}</td>
                    <td className="mono">{m.model || '—'}</td>
                    <td>{m.type ? humanize(m.type) : '—'}</td>
                    <td>
                      <CapChips caps={m.capabilities} />
                    </td>
                    <td className="mono">{m.priority}</td>
                    <td>
                      <Badge
                        status={m.enabled ? 'READY' : 'DISABLED'}
                        label={m.enabled ? 'Enabled' : 'Disabled'}
                      />
                    </td>
                    <td className="muted mono">
                      {m.cost_input === null && m.cost_output === null
                        ? '—'
                        : `${m.cost_input ?? '?'} / ${m.cost_output ?? '?'}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </FetchCard>
      </div>

      {/* Task routing needs tasks + config; models/health degrade gracefully */}
      <div className="section-gap">
        <Card title="Task routing">
          {tasks.loading && tasks.data === null ? (
            <Loading label="Loading task routing…" />
          ) : tasks.error && tasks.data === null ? (
            <ErrorState error={tasks.error} onRetry={() => void tasks.refresh()} />
          ) : config.error && config.data === null ? (
            <ErrorState error={config.error} onRetry={() => void config.refresh()} />
          ) : tasks.data === null || config.data === null ? null : (
            <TaskRouting
              tasks={tasks.data}
              config={config.data}
              models={models.data}
              healthMap={healthMap}
              modelsError={models.error && models.data === null ? models.error.message : null}
            />
          )}
        </Card>
      </div>

      <div className="section-gap">
        <FetchCard
          title="Health"
          state={health}
          emptyWhen={(d) => d.length === 0}
          empty={{
            title: 'No providers to health-check',
            hint: envHint,
          }}
        >
          {(data) => (
            <>
              {data.map((h) => (
                <div
                  key={h.provider}
                  style={{
                    display: 'flex',
                    gap: 10,
                    alignItems: 'center',
                    padding: '6px 0',
                  }}
                >
                  <span style={{ minWidth: 180 }}>{h.provider}</span>
                  <Badge status={h.health} />
                </div>
              ))}
              <p className="muted" style={{ margin: '10px 0 0', fontSize: 12 }}>
                The health endpoint reports states only (healthy / degraded /
                unavailable / unknown) — it returns no diagnostic or error
                strings, and never any credential material.
              </p>
            </>
          )}
        </FetchCard>

        <FetchCard title="Routing configuration" state={config}>
          {(c) => (
            <KV
              rows={[
                [
                  'Fallback enabled',
                  <Badge
                    key="fb"
                    status={c.fallback_enabled ? 'READY' : 'DISABLED'}
                    label={c.fallback_enabled ? 'Enabled' : 'Disabled'}
                  />,
                ],
                ['Max retries', String(c.max_retries)],
                ['Retry backoff base', `${c.retry_backoff_base}×`],
                ['Routing version', c.routing_version],
                [
                  'Default LLM',
                  <span key="llm" className="mono">
                    {c.default_llm_provider || '—'}
                    {c.default_llm_model ? ` · ${c.default_llm_model}` : ''}
                  </span>,
                ],
                [
                  'Default VLM',
                  <span key="vlm" className="mono">
                    {c.default_vlm_provider || '—'}
                    {c.default_vlm_model ? ` · ${c.default_vlm_model}` : ''}
                  </span>,
                ],
              ]}
            />
          )}
        </FetchCard>
      </div>

      <div className="section-gap">
        <VoicesCard />
      </div>

    </>
  );
}

/* ── task routing block ────────────────────────────────────────────────── */

function TaskRouting({
  tasks,
  config,
  models,
  healthMap,
  modelsError,
}: {
  tasks: TaskMap;
  config: RoutingConfig;
  models: ModelInfo[] | null;
  healthMap: Map<string, string>;
  modelsError: string | null;
}) {
  const entries = Object.entries(tasks);
  if (entries.length === 0) {
    return <EmptyState title="No AI tasks reported by the backend" />;
  }
  return (
    <>
      {entries.map(([task, caps]) => {
        const needsVision = caps.includes('vision');
        const override = config.task_overrides[task];
        const primaryProvider =
          override?.provider ||
          (needsVision ? config.default_vlm_provider : config.default_llm_provider) ||
          '';
        const primaryModel =
          override?.model ||
          (needsVision ? config.default_vlm_model : config.default_llm_model) ||
          '';
        const fallbacks = (models ?? [])
          .filter(
            (m) =>
              m.enabled &&
              capsSatisfied(caps, m.capabilities) &&
              !(m.provider === primaryProvider && m.model === primaryModel),
          )
          .sort((a, b) => a.priority - b.priority);

        return (
          <div
            key={task}
            style={{
              padding: '10px 0',
              borderTop: '1px solid var(--border)',
            }}
          >
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <strong>{humanize(task)}</strong>
              <CapChips caps={caps} />
              {override ? (
                <span className="badge info">Task override</span>
              ) : (
                <span className="badge muted">Default routing</span>
              )}
            </div>
            <div style={{ marginTop: 6 }}>
              <KV
                rows={[
                  [
                    'Primary',
                    primaryProvider ? (
                      <span key="p">
                        <span className="mono">
                          {primaryProvider}
                          {primaryModel ? ` · ${primaryModel}` : ''}
                        </span>{' '}
                        <Badge
                          status={healthFor(healthMap, primaryProvider) ?? 'unknown'}
                        />
                      </span>
                    ) : (
                      <span className="muted">
                        No provider configured for this task
                      </span>
                    ),
                  ],
                ]}
              />
            </div>
            <div style={{ marginTop: 6 }}>
              <div className="muted" style={{ fontSize: 12 }}>
                Fallback chain{' '}
                {config.fallback_enabled
                  ? '(enabled providers with matching capabilities, by priority)'
                  : '— disabled in routing config'}
              </div>
              {modelsError ? (
                <div className="muted" style={{ fontSize: 12 }}>
                  Model list unavailable: {modelsError}
                </div>
              ) : !config.fallback_enabled ? null : fallbacks.length === 0 ? (
                <div className="muted" style={{ fontSize: 12 }}>
                  No other enabled model matches the required capabilities.
                </div>
              ) : (
                <ol className="steps">
                  {fallbacks.map((m) => (
                    <li key={`${m.provider}:${m.model}`}>
                      <span className="mono">
                        {m.provider} · {m.model || '(default)'}
                      </span>
                      <Badge
                        status={healthFor(healthMap, m.provider) ?? 'unknown'}
                      />
                      <span className="muted" style={{ fontSize: 12 }}>
                        priority {m.priority}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        );
      })}
    </>
  );
}
