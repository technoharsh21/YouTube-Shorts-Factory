'use client';

import type { ApiError } from '@/lib/api';
import { humanize } from '@/components/ui';
import {
  CapabilityChips,
  IconLock,
  IconSearch,
  IconX,
  LightErrorState,
  LightLoading,
  SectionCard,
  StatusBadge,
} from './ui-primitives';
import {
  capsSatisfied,
  healthFor,
  type ModelInfo,
  type RoutingConfig,
  type TaskMap,
} from './types';

export function TaskRoutingSection({
  tasks,
  tasksLoading,
  tasksError,
  onRetryTasks,
  config,
  configError,
  onRetryConfig,
  models,
  modelsError,
  healthMap,
  taskQuery,
  onTaskQueryChange,
}: {
  tasks: TaskMap | null;
  tasksLoading: boolean;
  tasksError: ApiError | null;
  onRetryTasks: () => void;
  config: RoutingConfig | null;
  configError: ApiError | null;
  onRetryConfig: () => void;
  models: ModelInfo[] | null;
  modelsError: string | null;
  healthMap: Map<string, string>;
  taskQuery: string;
  onTaskQueryChange: (q: string) => void;
}) {
  const q = taskQuery.trim().toLowerCase();
  const entries = Object.entries(tasks ?? {}).filter(([task]) =>
    q ? humanize(task).toLowerCase().includes(q) || task.toLowerCase().includes(q) : true,
  );

  return (
    <SectionCard
      title="Task Routing"
      subtitle="Primary → fallback model chain per AI pipeline stage"
      right={
        <div className="relative">
          <IconSearch className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            type="search"
            value={taskQuery}
            onChange={(e) => onTaskQueryChange(e.target.value)}
            placeholder="Filter tasks…"
            aria-label="Filter AI pipeline tasks"
            className="w-48 rounded-lg border border-slate-800 bg-[#19212e] py-1.5 pr-7 pl-8 text-xs text-slate-200 placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none"
          />
          {taskQuery && (
            <button
              type="button"
              onClick={() => onTaskQueryChange('')}
              aria-label="Clear task filter"
              className="absolute top-1/2 right-2 -translate-y-1/2 rounded border-0 bg-transparent p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-400"
            >
              <IconX className="h-3 w-3" />
            </button>
          )}
        </div>
      }
    >
      {tasksLoading && tasks === null ? (
        <LightLoading label="Loading task routing…" />
      ) : tasksError && tasks === null ? (
        <LightErrorState error={tasksError} onRetry={onRetryTasks} />
      ) : configError && config === null ? (
        <LightErrorState error={configError} onRetry={onRetryConfig} />
      ) : tasks === null || config === null ? null : entries.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-800 bg-[#111722]/70 px-4 py-6 text-center text-sm text-slate-400">
          {q ? `No tasks matching "${taskQuery}".` : 'No AI tasks reported by the backend.'}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <th className="px-3.5 py-3">Task</th>
                <th className="px-3.5 py-3">Capabilities</th>
                <th className="px-3.5 py-3">Route Chain</th>
                <th className="px-3.5 py-3 text-right">Mode</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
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

                const primaryHealth = primaryProvider
                  ? (healthFor(healthMap, primaryProvider) ?? 'unknown')
                  : 'unknown';

                return (
                  <tr key={task} className="transition-colors hover:bg-slate-800/40">
                    <td className="px-3.5 py-3.5 align-middle">
                      <div className="font-medium text-slate-100">{humanize(task)}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-400">{task}</div>
                    </td>
                    <td className="px-3.5 py-3.5 align-middle">
                      <CapabilityChips caps={caps} />
                    </td>
                    <td className="px-3.5 py-3.5 align-middle">
                      <div className="flex flex-wrap items-center gap-2">
                        {primaryProvider ? (
                          <span className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-[#111722] px-2.5 py-1 font-mono text-xs whitespace-nowrap text-slate-100">
                            <StatusBadge status={primaryHealth} size="sm" />
                            <span className="font-medium">
                              {primaryProvider}
                              {primaryModel ? ` · ${primaryModel}` : ''}
                            </span>
                          </span>
                        ) : (
                          <span className="text-xs text-slate-400">Unconfigured</span>
                        )}
                        {!modelsError &&
                          config.fallback_enabled &&
                          fallbacks.map((m) => (
                            <span
                              key={`${m.provider}:${m.model}`}
                              className="inline-flex items-center gap-1.5 text-xs text-slate-400"
                            >
                              <span aria-hidden="true" className="font-semibold text-slate-400">
                                →
                              </span>
                              <span className="rounded-md border border-slate-800 bg-[#19212e] px-2 py-0.5 font-mono text-[11px] text-slate-400">
                                {m.provider} · {m.model || 'default'}
                              </span>
                            </span>
                          ))}
                      </div>
                    </td>
                    <td className="px-3.5 py-3.5 text-right align-middle">
                      <span
                        className={`inline-flex rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                          override
                            ? 'border-blue-500/30 bg-blue-500/15 text-blue-300'
                            : 'border-slate-800 bg-slate-800 text-slate-400'
                        }`}
                      >
                        {override ? 'Override' : 'Default'}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </SectionCard>
  );
}

export function RoutingPolicySection({
  config,
  loading,
  error,
  onRetry,
}: {
  config: RoutingConfig | null;
  loading: boolean;
  error: ApiError | null;
  onRetry: () => void;
}) {
  return (
    <SectionCard
      title="Routing Policy"
      subtitle="Global defaults and retry thresholds"
      right={
        <span
          className="inline-flex items-center gap-1 rounded-full border border-slate-800 bg-slate-800 px-2.5 py-0.5 text-[11px] font-medium text-slate-400"
          title="Configured server-side via environment variables"
        >
          <IconLock className="h-3 w-3 text-slate-400" />
          Read-only
        </span>
      }
    >
      {loading && config === null ? (
        <LightLoading />
      ) : error && config === null ? (
        <LightErrorState error={error} onRetry={onRetry} />
      ) : config ? (
        <div className="space-y-4">
          <dl className="m-0 divide-y divide-slate-800/70 text-sm">
            <PolicyRow
              label="Default LLM"
              hint="Primary provider & model for text tasks"
              value={
                <code className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-200">
                  {config.default_llm_provider || '—'}
                  {config.default_llm_model ? ` · ${config.default_llm_model}` : ''}
                </code>
              }
            />
            <PolicyRow
              label="Default VLM"
              hint="Primary provider & model for vision tasks"
              value={
                <code className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-200">
                  {config.default_vlm_provider || '—'}
                  {config.default_vlm_model ? ` · ${config.default_vlm_model}` : ''}
                </code>
              }
            />
            <PolicyRow
              label="Fallback Policy"
              hint="Automatic failover to secondary models"
              value={
                <StatusBadge
                  status={config.fallback_enabled ? 'ready' : 'disabled'}
                  label={config.fallback_enabled ? 'Enabled' : 'Disabled'}
                />
              }
            />
            <PolicyRow
              label="Maximum Retries"
              hint="Attempts before failing or falling back"
              value={
                <span className="font-mono text-xs font-semibold text-slate-100">
                  {config.max_retries}
                </span>
              }
            />
            <PolicyRow
              label="Retry Backoff"
              hint="Exponential delay multiplier"
              value={
                <span className="font-mono text-xs font-semibold text-slate-100">
                  {config.retry_backoff_base}×
                </span>
              }
            />
            <PolicyRow
              label="Routing Version"
              hint="Active policy schema version"
              value={
                <span className="rounded-md border border-slate-800 bg-[#111722] px-2 py-0.5 font-mono text-xs text-slate-300">
                  v{config.routing_version}
                </span>
              }
            />
          </dl>
          <p className="m-0 rounded-lg border border-slate-800/80 bg-[#111722] px-3 py-2 text-xs text-slate-400">
            Routing policy values are managed server-side in <code className="font-mono text-slate-300">.env</code> and applied across all pipeline stages.
          </p>
        </div>
      ) : null}
    </SectionCard>
  );
}

function PolicyRow({
  label,
  hint,
  value,
}: {
  label: string;
  hint: string;
  value: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <dt className="text-xs font-semibold text-slate-200">{label}</dt>
        <div className="text-[11px] text-slate-400">{hint}</div>
      </div>
      <dd className="m-0 shrink-0 text-right">{value}</dd>
    </div>
  );
}
