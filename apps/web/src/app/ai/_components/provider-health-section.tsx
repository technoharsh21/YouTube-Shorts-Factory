'use client';

import { fmtAgo, type ApiError } from '@/lib/api';
import {
  CapabilityChips,
  IconSpinner,
  LatencyMeter,
  LightErrorState,
  LightLoading,
  RoleBadge,
  SectionCard,
  StatusBadge,
} from './ui-primitives';
import type { HealthStatus, ModelInfo, ProviderInfo } from './types';

export function ProviderHealthSection({
  providers,
  providersLoading,
  providersError,
  onRetryProviders,
  healthByProvider,
  checkingProviders,
  healthCheckError,
  typeFilter,
  onTypeFilterChange,
  onCheckProvider,
  extraModels,
}: {
  providers: ProviderInfo[];
  providersLoading: boolean;
  providersError: ApiError | null;
  onRetryProviders: () => void;
  healthByProvider: Map<string, HealthStatus>;
  checkingProviders: string[];
  healthCheckError: string | null;
  typeFilter: 'all' | 'llm' | 'vlm';
  onTypeFilterChange: (next: 'all' | 'llm' | 'vlm') => void;
  onCheckProvider: (provider: string) => void;
  extraModels: ModelInfo[];
}) {
  const filteredProviders = providers.filter((p) =>
    typeFilter === 'all' ? true : p.type.toLowerCase() === typeFilter,
  );

  return (
    <>
      <SectionCard
        title="Provider Health & Metrics"
        subtitle="Real-time connectivity, response latency, and model bindings"
        right={
          <div
            className="inline-flex rounded-lg border border-slate-800 bg-slate-800 p-0.5 text-xs"
            role="tablist"
            aria-label="Filter providers by role"
          >
            {(['all', 'llm', 'vlm'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={typeFilter === tab}
                onClick={() => onTypeFilterChange(tab)}
                className={`rounded-md border-0 px-2.5 py-1 font-medium uppercase transition focus-visible:outline-2 focus-visible:outline-blue-600 ${
                  typeFilter === tab
                    ? 'bg-[#19212e] text-slate-100 shadow-xs'
                    : 'bg-transparent text-slate-400 hover:bg-slate-800/60 hover:text-slate-100'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>
        }
      >
        {providersLoading && providers.length === 0 ? (
          <LightLoading label="Loading providers…" />
        ) : providersError && providers.length === 0 ? (
          <LightErrorState error={providersError} onRetry={onRetryProviders} />
        ) : filteredProviders.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-800 bg-[#111722]/70 px-4 py-6 text-center text-sm text-slate-400">
            No providers match this filter. Configure{' '}
            <code className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-xs text-slate-200">
              SSF_AI_PROVIDER
            </code>{' '}
            /{' '}
            <code className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-xs text-slate-200">
              SSF_VLM_PROVIDER
            </code>{' '}
            in <code className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-xs text-slate-200">.env</code>.
          </div>
        ) : (
          <div className="space-y-3">
            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full min-w-[780px] border-collapse text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    <th className="px-4 py-3">Provider</th>
                    <th className="px-4 py-3">Role</th>
                    <th className="px-4 py-3">Model</th>
                    <th className="px-4 py-3">Capabilities</th>
                    <th className="px-4 py-3">Latency</th>
                    <th className="px-4 py-3">Checked</th>
                    <th className="px-4 py-3">Health</th>
                    <th className="px-4 py-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                  {filteredProviders.map((p) => {
                    const checkingThis = checkingProviders.includes(p.name);
                    const healthRow =
                      healthByProvider.get(p.name) ??
                      healthByProvider.get(p.name.replace(/^vlm-/, '')) ??
                      healthByProvider.get(`vlm-${p.name}`);
                    const status = healthRow?.health ?? p.health;

                    return (
                      <tr
                        key={`${p.type}:${p.name}`}
                        className="transition-colors hover:bg-slate-800/40"
                      >
                        <td className="px-4 py-3.5 align-middle">
                          <div className="font-semibold text-slate-100">{p.name}</div>
                          {healthRow?.error && (
                            <div
                              className="mt-0.5 max-w-xs truncate text-xs text-rose-400"
                              title={healthRow.error}
                            >
                              {healthRow.error}
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3.5 align-middle">
                          <RoleBadge role={p.type} />
                        </td>
                        <td className="px-4 py-3.5 align-middle">
                          <code className="inline-block rounded-md border border-slate-800 bg-[#111722] px-2 py-0.5 font-mono text-xs whitespace-nowrap text-slate-200">
                            {p.model || '—'}
                          </code>
                        </td>
                        <td className="px-4 py-3.5 align-middle">
                          <CapabilityChips caps={p.capabilities} />
                        </td>
                        <td className="px-4 py-3.5 align-middle">
                          <LatencyMeter ms={healthRow?.latency_ms} />
                        </td>
                        <td className="px-4 py-3.5 align-middle text-xs whitespace-nowrap text-slate-400">
                          {healthRow?.checked_at ? fmtAgo(healthRow.checked_at) : '—'}
                        </td>
                        <td className="px-4 py-3.5 align-middle">
                          <StatusBadge status={checkingThis ? 'checking' : status} />
                        </td>
                        <td className="px-4 py-3.5 text-right align-middle">
                          <button
                            type="button"
                            onClick={() => onCheckProvider(p.name)}
                            disabled={checkingThis}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-[#19212e] px-3 py-1.5 text-xs font-medium text-slate-300 shadow-2xs transition hover:border-slate-700 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {checkingThis ? (
                              <>
                                <IconSpinner className="h-3.5 w-3.5 animate-spin text-blue-400" />
                                Checking…
                              </>
                            ) : (
                              'Check'
                            )}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {healthCheckError && (
              <div
                role="alert"
                className="rounded-lg border border-rose-500/25 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-300"
              >
                {healthCheckError}
              </div>
            )}
          </div>
        )}
      </SectionCard>

      {extraModels.length > 0 && (
        <SectionCard
          title="Additional Registered Models"
          subtitle="Secondary models available for fallback chains"
        >
          <div className="overflow-x-auto rounded-lg border border-slate-800">
            <table className="w-full min-w-[640px] border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  <th className="px-4 py-3">Provider</th>
                  <th className="px-4 py-3">Model</th>
                  <th className="px-4 py-3">Role</th>
                  <th className="px-4 py-3">Capabilities</th>
                  <th className="px-4 py-3">Priority</th>
                  <th className="px-4 py-3 text-right">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                {extraModels.map((m) => (
                  <tr
                    key={`${m.provider}:${m.model}`}
                    className="transition-colors hover:bg-slate-800/40"
                  >
                    <td className="px-4 py-3 font-medium text-slate-100">{m.provider}</td>
                    <td className="px-4 py-3">
                      <code className="rounded-md border border-slate-800 bg-[#111722] px-2 py-0.5 font-mono text-xs text-slate-200">
                        {m.model || '—'}
                      </code>
                    </td>
                    <td className="px-4 py-3">
                      <RoleBadge role={m.type} />
                    </td>
                    <td className="px-4 py-3">
                      <CapabilityChips caps={m.capabilities} />
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-400">{m.priority}</td>
                    <td className="px-4 py-3 text-right">
                      <StatusBadge
                        status={m.enabled ? 'ready' : 'failed'}
                        label={m.enabled ? 'Enabled' : 'Disabled'}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </SectionCard>
      )}
    </>
  );
}
