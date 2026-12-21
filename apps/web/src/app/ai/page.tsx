'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, useApi } from '@/lib/api';
import { ProviderHealthSection } from './_components/provider-health-section';
import { RoutingPolicySection, TaskRoutingSection } from './_components/routing-section';
import type {
  HealthStatus,
  ModelInfo,
  ProviderInfo,
  RoutingConfig,
  TaskMap,
} from './_components/types';
import {
  IconActivity,
  IconGitBranch,
  IconLock,
  IconRefresh,
  IconServer,
  IconShield,
  IconSpinner,
  OverviewCard,
  StatusBadge,
} from './_components/ui-primitives';
import { VoicesSection } from './_components/voices-section';

export default function AiPage() {
  const providers = useApi<ProviderInfo[]>('/ai/providers');
  const models = useApi<ModelInfo[]>('/ai/models');
  const health = useApi<HealthStatus[]>('/ai/health');
  const config = useApi<RoutingConfig>('/ai/config');
  const tasks = useApi<TaskMap>('/ai/tasks');

  const [checkingProviders, setCheckingProviders] = useState<string[]>([]);
  const [healthCheckError, setHealthCheckError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [voicesRefreshSignal, setVoicesRefreshSignal] = useState(0);
  const [typeFilter, setTypeFilter] = useState<'all' | 'llm' | 'vlm'>('all');
  const [taskQuery, setTaskQuery] = useState('');
  const autoCheckedRef = useRef(false);

  const runHealthChecks = useCallback(
    async (targets?: string[]) => {
      const list = targets ?? (health.data ?? []).map((h) => h.provider);
      if (list.length === 0) return;
      setHealthCheckError(null);
      setCheckingProviders((prev) => Array.from(new Set([...prev, ...list])));
      try {
        const results = await Promise.allSettled(
          list.map((provider) =>
            api<HealthStatus>('/ai/health-check', {
              method: 'POST',
              json: { provider },
            }),
          ),
        );
        const failed = results.find((r) => r.status === 'rejected');
        if (failed && failed.status === 'rejected') {
          setHealthCheckError(
            failed.reason instanceof Error
              ? failed.reason.message
              : 'Health check failed.',
          );
        }
        await Promise.all([health.refresh(), providers.refresh()]);
      } finally {
        setCheckingProviders((prev) => prev.filter((p) => !list.includes(p)));
      }
    },
    [health, providers],
  );

  useEffect(() => {
    if (autoCheckedRef.current || !health.data || health.data.length === 0) {
      return;
    }
    autoCheckedRef.current = true;
    void runHealthChecks(health.data.map((h) => h.provider));
  }, [health.data, runHealthChecks]);

  const isCheckingAny = checkingProviders.length > 0;

  const refreshAll = async () => {
    setRefreshing(true);
    try {
      setVoicesRefreshSignal((n) => n + 1);
      await Promise.all([
        providers.refresh(),
        models.refresh(),
        health.refresh(),
        config.refresh(),
        tasks.refresh(),
      ]);
    } finally {
      setRefreshing(false);
    }
  };

  const providerList = providers.data ?? [];
  const healthByProvider = new Map((health.data ?? []).map((h) => [h.provider, h]));
  const healthMap = new Map((health.data ?? []).map((h) => [h.provider, h.health]));
  const modelList = models.data ?? [];
  const healthyCount = (health.data ?? []).filter((h) => h.is_healthy).length;
  const providerKeys = new Set(providerList.map((p) => `${p.name}:${p.model}`));
  const extraModels = modelList.filter(
    (m) => !providerKeys.has(`${m.provider}:${m.model}`),
  );
  const taskMap = tasks.data ?? {};
  const taskCount = Object.keys(taskMap).length;
  const overrideCount = config.data
    ? Object.keys(config.data.task_overrides).length
    : 0;

  const healthTone: 'default' | 'ok' | 'warn' | 'err' =
    health.data && health.data.some((h) => h.is_unavailable)
      ? 'err'
      : health.data && health.data.some((h) => h.is_degraded)
        ? 'warn'
        : health.data && health.data.length > 0 && healthyCount === health.data.length
          ? 'ok'
          : 'default';

  const gatewayStatusLabel = isCheckingAny
    ? 'Checking'
    : healthTone === 'ok'
      ? 'Operational'
      : healthTone === 'err'
        ? 'Unavailable'
        : healthTone === 'warn'
          ? 'Degraded'
          : 'Pending';

  const gatewayStatusKey = isCheckingAny
    ? 'checking'
    : healthTone === 'ok'
      ? 'operational'
      : healthTone === 'err'
        ? 'unavailable'
        : healthTone === 'warn'
          ? 'degraded'
          : 'unknown';

  const roleSummary = providerList
    .map((p) => p.type.toUpperCase())
    .filter(Boolean)
    .join(' · ');

  return (
    <div className="ai-dashboard min-h-screen text-slate-100">
      <div className="mx-auto max-w-[1360px] space-y-6 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        {/* A. Page Header */}
        <header className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-6">
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="m-0 text-2xl font-semibold tracking-tight text-slate-100">
                AI Gateway &amp; Models
              </h1>
              <StatusBadge status={gatewayStatusKey} label={gatewayStatusLabel} />
              <span className="inline-flex items-center gap-1 rounded-full border border-slate-800 bg-[#19212e] px-2.5 py-0.5 text-[11px] font-medium text-slate-400 shadow-2xs">
                <IconLock className="h-3 w-3 text-slate-400" />
                Keys server-side only
              </span>
            </div>
            <p className="m-0 max-w-2xl text-sm text-slate-400">
              Monitor LLM &amp; VLM provider connectivity, inspect fallback routing chains across pipeline stages, and manage local Piper TTS narration voices.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => void runHealthChecks()}
              disabled={isCheckingAny || !health.data?.length}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white shadow-2xs transition hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-400"
            >
              {isCheckingAny ? (
                <>
                  <IconSpinner className="h-3.5 w-3.5 animate-spin" />
                  Checking Gateways…
                </>
              ) : (
                <>
                  <IconActivity className="h-3.5 w-3.5" />
                  Run Health Check
                </>
              )}
            </button>
            <button
              type="button"
              onClick={() => void refreshAll()}
              disabled={refreshing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-[#19212e] px-3.5 py-2 text-xs font-medium text-slate-300 shadow-2xs transition hover:border-slate-700 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-blue-600 disabled:opacity-50"
            >
              <IconRefresh className={`h-3.5 w-3.5 text-slate-400 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </header>

        {/* B. Gateway Overview */}
        <section aria-label="Gateway Overview" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <OverviewCard
            icon={<IconServer className="h-4 w-4" />}
            label="Configured Gateways"
            value={providerList.length}
            sub={
              config.data?.default_llm_model
                ? `${roleSummary || 'Active'} · ${config.data.default_llm_model}`
                : roleSummary || 'None configured'
            }
          />
          <OverviewCard
            icon={<IconActivity className="h-4 w-4" />}
            label="Live Connections"
            value={health.data ? `${healthyCount}/${health.data.length}` : '—'}
            sub={
              isCheckingAny
                ? 'Probing provider endpoints…'
                : health.data
                  ? `${healthyCount} healthy · ${health.data.length - healthyCount} non-healthy`
                  : 'Waiting for status'
            }
            tone={healthTone}
          />
          <OverviewCard
            icon={<IconGitBranch className="h-4 w-4" />}
            label="Active AI Stages"
            value={taskCount}
            sub={
              config.data
                ? `${overrideCount} task overrides · ${Math.max(0, taskCount - overrideCount)} default`
                : 'Routed pipeline tasks'
            }
          />
          <OverviewCard
            icon={<IconShield className="h-4 w-4" />}
            label="Fallback Policy"
            value={config.data ? (config.data.fallback_enabled ? 'Active' : 'Off') : '—'}
            sub={
              config.data
                ? `Max ${config.data.max_retries} retries · ${config.data.retry_backoff_base}× backoff`
                : undefined
            }
            tone={config.data?.fallback_enabled ? 'ok' : 'default'}
          />
        </section>

        {/* C. Provider Health & Metrics */}
        <ProviderHealthSection
          providers={providerList}
          providersLoading={providers.loading}
          providersError={providers.error}
          onRetryProviders={() => void providers.refresh()}
          healthByProvider={healthByProvider}
          checkingProviders={checkingProviders}
          healthCheckError={healthCheckError}
          typeFilter={typeFilter}
          onTypeFilterChange={setTypeFilter}
          onCheckProvider={(provider) => void runHealthChecks([provider])}
          extraModels={extraModels}
        />

        {/* D. Task Routing + E. Routing Policy */}
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          <div className="xl:col-span-2">
            <TaskRoutingSection
              tasks={tasks.data}
              tasksLoading={tasks.loading}
              tasksError={tasks.error}
              onRetryTasks={() => void tasks.refresh()}
              config={config.data}
              configError={config.error}
              onRetryConfig={() => void config.refresh()}
              models={models.data}
              modelsError={models.error && models.data === null ? models.error.message : null}
              healthMap={healthMap}
              taskQuery={taskQuery}
              onTaskQueryChange={setTaskQuery}
            />
          </div>
          <div className="xl:col-span-1">
            <RoutingPolicySection
              config={config.data}
              loading={config.loading}
              error={config.error}
              onRetry={() => void config.refresh()}
            />
          </div>
        </div>

        {/* F. Narration Voices + G. Upload Piper Models */}
        <VoicesSection refreshSignal={voicesRefreshSignal} />
      </div>
    </div>
  );
}
