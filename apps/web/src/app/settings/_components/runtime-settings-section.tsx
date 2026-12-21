'use client';

import { useEffect, useMemo, useState } from 'react';
import { api, useApi } from '@/lib/api';
import {
  IconEye,
  IconEyeOff,
  IconLock,
  IconSearch,
  IconSpinner,
  IconX,
  InlineConfirmButton,
  LightErrorState,
  LightLoading,
  LightSuccessBanner,
  SectionCard,
  StatusBadge,
} from './ui';

type ModelOption = { id: string; label: string };

type SecretStatus = {
  configured: boolean;
  masked: string | null;
  source: 'db' | 'env' | 'unset';
};

type FieldMeta = {
  key: string;
  type: 'boolean' | 'number' | 'string' | 'select' | 'color' | 'secret' | 'model_rpm_map';
  options: string[] | null;
  is_secret: boolean;
  overridden: boolean;
};

type SettingsGroup = {
  id: string;
  title: string;
  description: string;
  fields: FieldMeta[];
};

type RuntimeSettingsPayload = {
  values: Record<string, unknown>;
  secrets: Record<string, SecretStatus>;
  overrides: string[];
  defaults: Record<string, unknown>;
  groups: SettingsGroup[];
  ai_models: Record<string, ModelOption[]>;
  vlm_models: Record<string, ModelOption[]>;
};

const TASK_MODEL_PROVIDER_MAP: Record<string, string> = {
  ai_evaluation_model: 'ai_evaluation_provider',
  ai_narration_model: 'ai_narration_provider',
  ai_vision_model: 'ai_vision_provider',
  ai_requirement_model: 'ai_requirement_provider',
  ai_director_model: 'ai_director_provider',
};

function humanizeKey(key: string): string {
  return key
    .replace(/_/g, ' ')
    .replace(/\b(ai|vlm|tts|yt|fps|crf|rpm|tpm|rpd|iou|ema|wpm|url|id)\b/gi, (m) => m.toUpperCase())
    .replace(/^\w/, (c) => c.toUpperCase());
}

const inputCls =
  'w-full rounded-lg border border-slate-800 bg-[#19212e] px-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none';

function ModelSelectField({
  value,
  options,
  onChange,
}: {
  value: string;
  options: ModelOption[];
  onChange: (next: string) => void;
}) {
  const knownIds = useMemo(() => new Set(options.map((o) => o.id)), [options]);
  const [customMode, setCustomMode] = useState(false);
  const isCustom = customMode || (value !== '' && !knownIds.has(value));

  return (
    <div className="flex flex-col gap-1.5">
      <select
        value={isCustom ? '__custom__' : value}
        onChange={(e) => {
          const next = e.target.value;
          if (next === '__custom__') {
            setCustomMode(true);
          } else {
            setCustomMode(false);
            onChange(next);
          }
        }}
        className={inputCls}
      >
        <option value="">(default / unset)</option>
        {options.map((opt) => (
          <option key={opt.id} value={opt.id}>
            {opt.label} ({opt.id})
          </option>
        ))}
        <option value="__custom__">Custom model ID…</option>
      </select>
      {isCustom ? (
        <input
          type="text"
          value={value}
          placeholder="Enter custom model ID"
          onChange={(e) => onChange(e.target.value)}
          className={`${inputCls} font-mono`}
        />
      ) : null}
    </div>
  );
}

function ModelRpmMapEditor({
  value,
  defaultRpm,
  activeModel,
  onChange,
}: {
  value: Record<string, number>;
  defaultRpm: number;
  activeModel: string;
  onChange: (next: Record<string, number>) => void;
}) {
  if (!activeModel) {
    return (
      <span className="text-xs text-slate-400">
        Select an AI model above to configure its RPM limit.
      </span>
    );
  }

  const rpmVal = value[activeModel] ?? defaultRpm;
  const setModelRpm = (rpm: number) => {
    const safe = Number.isFinite(rpm) && rpm >= 1 ? Math.floor(rpm) : 1;
    onChange({ ...value, [activeModel]: safe });
  };

  return (
    <div className="flex flex-wrap items-center gap-2.5">
      <code className="rounded border border-slate-800 bg-[#111722] px-2 py-1 font-mono text-xs font-medium text-slate-200">
        {activeModel}
      </code>
      <input
        type="number"
        min={1}
        step={1}
        value={String(rpmVal)}
        onChange={(e) => setModelRpm(Number(e.target.value))}
        className="w-24 rounded-lg border border-slate-800 bg-[#19212e] px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none"
      />
      <span className="text-xs text-slate-400">req/min</span>
    </div>
  );
}

export function RuntimeSettingsSection({
  onSaved,
  refreshSignal,
}: {
  onSaved?: () => void;
  refreshSignal?: number;
}) {
  const { data, loading, error, refresh, setData } = useApi<RuntimeSettingsPayload>(
    `/settings${refreshSignal ? `?_r=${refreshSignal}` : ''}`,
  );

  const [activeGroupId, setActiveGroupId] = useState<string>('ai');
  const [search, setSearch] = useState('');
  const [draftValues, setDraftValues] = useState<Record<string, unknown>>({});
  const [draftSecrets, setDraftSecrets] = useState<Record<string, string>>({});
  const [revealedSecrets, setRevealedSecrets] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);

  useEffect(() => {
    if (data) {
      setDraftValues(data.values);
      setDraftSecrets({});
    }
  }, [data]);

  const dirtyValueKeys = useMemo(() => {
    if (!data) return [];
    return Object.keys(draftValues).filter(
      (k) => JSON.stringify(draftValues[k]) !== JSON.stringify(data.values[k]),
    );
  }, [data, draftValues]);

  const dirtySecretKeys = useMemo(
    () => Object.keys(draftSecrets).filter((k) => draftSecrets[k] !== undefined),
    [draftSecrets],
  );

  const totalDirty = dirtyValueKeys.length + dirtySecretKeys.length;

  const setVal = (key: string, next: unknown) => {
    setSaveMsg(null);
    setSaveErr(null);
    setDraftValues((prev) => {
      const updated = { ...prev, [key]: next };
      if (key === 'ai_provider' && data) {
        const nextProvider = String(next || '');
        const models = data.ai_models[nextProvider] ?? [];
        const curModel = String(prev.ai_model ?? '');
        const oldProvider = String(prev.ai_provider ?? '');
        const oldModels = new Set((data.ai_models[oldProvider] ?? []).map((m) => m.id));
        if (models.length > 0 && (!curModel || oldModels.has(curModel))) {
          updated.ai_model = models[0].id;
        } else if (nextProvider === 'none') {
          updated.ai_model = '';
        }
      }
      if (key === 'vlm_provider' && data) {
        const nextProvider = String(next || '');
        const models = data.vlm_models[nextProvider] ?? [];
        const curModel = String(prev.vlm_model ?? '');
        const oldProvider = String(prev.vlm_provider ?? '');
        const oldModels = new Set((data.vlm_models[oldProvider] ?? []).map((m) => m.id));
        if (models.length > 0 && (!curModel || oldModels.has(curModel))) {
          updated.vlm_model = models[0].id;
        }
      }
      return updated;
    });
  };

  const handleSave = async () => {
    if (!data || totalDirty === 0) return;
    setSaving(true);
    setSaveMsg(null);
    setSaveErr(null);
    try {
      const valuesPayload: Record<string, unknown> = {};
      for (const k of dirtyValueKeys) {
        valuesPayload[k] = draftValues[k];
      }
      const secretsPayload: Record<string, string | null> = {};
      for (const k of dirtySecretKeys) {
        secretsPayload[k] = draftSecrets[k] === '' ? null : draftSecrets[k];
      }
      const updated = await api<RuntimeSettingsPayload>('/settings', {
        method: 'PUT',
        json: { values: valuesPayload, secrets: secretsPayload },
      });
      setData(updated);
      setDraftValues(updated.values);
      setDraftSecrets({});
      setSaveMsg('Settings saved and applied immediately.');
      onSaved?.();
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const handleDiscard = () => {
    if (!data) return;
    setDraftValues(data.values);
    setDraftSecrets({});
    setSaveMsg(null);
    setSaveErr(null);
  };

  const handleResetGroup = async (group: SettingsGroup) => {
    setSaving(true);
    setSaveMsg(null);
    setSaveErr(null);
    try {
      const keys = group.fields.map((f) => f.key);
      const updated = await api<RuntimeSettingsPayload>('/settings/reset', {
        method: 'POST',
        json: { keys },
      });
      setData(updated);
      setDraftValues(updated.values);
      setDraftSecrets({});
      setSaveMsg(`Reset "${group.title}" overrides back to .env / built-in defaults.`);
      onSaved?.();
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const query = search.trim().toLowerCase();
  const activeGroup = data?.groups.find((g) => g.id === activeGroupId) ?? data?.groups[0];
  const visibleGroups = !data
    ? []
    : query
      ? data.groups
          .map((g) => ({
            ...g,
            fields: g.fields.filter(
              (f) =>
                f.key.toLowerCase().includes(query) ||
                humanizeKey(f.key).toLowerCase().includes(query),
            ),
          }))
          .filter((g) => g.fields.length > 0)
      : activeGroup
        ? [activeGroup]
        : [];

  return (
    <SectionCard
      id="section-runtime"
      title="Runtime Settings & API Keys"
      subtitle="Saved in SQLite with Fernet-encrypted API keys and applied immediately without restarting."
      right={
        <div className="flex flex-wrap items-center gap-2">
          {totalDirty > 0 && (
            <span className="inline-flex items-center rounded-full border border-amber-500/25 bg-amber-500/10 px-2.5 py-0.5 font-mono text-xs font-medium text-amber-300">
              {totalDirty} unsaved
            </span>
          )}
          <button
            type="button"
            onClick={handleDiscard}
            disabled={totalDirty === 0 || saving}
            className="inline-flex items-center rounded-lg border border-slate-800 bg-[#19212e] px-3 py-1.5 text-xs font-medium text-slate-300 transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-45"
          >
            Discard
          </button>
          <button
            type="button"
            onClick={() => void handleSave()}
            disabled={totalDirty === 0 || saving}
            className="inline-flex items-center gap-1.5 rounded-lg border-0 bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-400"
          >
            {saving ? (
              <>
                <IconSpinner className="h-3.5 w-3.5 animate-spin" />
                Saving…
              </>
            ) : (
              'Save Settings'
            )}
          </button>
        </div>
      }
    >
      {loading && !data ? (
        <LightLoading label="Loading runtime settings…" />
      ) : !data ? (
        <LightErrorState
          error={error ?? { message: 'Could not load runtime settings.' }}
          onRetry={() => void refresh()}
        />
      ) : (
        <div className="space-y-4">
          {saveErr && <LightErrorState error={{ message: saveErr }} />}
          <LightSuccessBanner message={saveMsg} />

          {/* Search & Category Selector */}
          <div className="flex flex-col gap-3">
            <div className="relative max-w-md">
              <IconSearch className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter settings by name (e.g. model, caption, api_key)…"
                aria-label="Filter runtime settings"
                className="w-full rounded-lg border border-slate-800 bg-[#19212e] py-2 pr-8 pl-9 text-xs text-slate-100 placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/15 focus:outline-none"
              />
              {search && (
                <button
                  type="button"
                  onClick={() => setSearch('')}
                  aria-label="Clear settings filter"
                  className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded border-0 bg-transparent p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-400"
                >
                  <IconX className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            {!query && (
              <div className="flex flex-wrap gap-1.5 rounded-xl border border-slate-800 bg-[#111722] p-1">
                {data.groups.map((g) => {
                  const active = g.id === activeGroup?.id;
                  const groupDirty = g.fields.some(
                    (f) => dirtyValueKeys.includes(f.key) || dirtySecretKeys.includes(f.key),
                  );
                  return (
                    <button
                      key={g.id}
                      type="button"
                      onClick={() => setActiveGroupId(g.id)}
                      className={`rounded-lg border-0 px-3 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-blue-600 ${
                        active
                          ? 'bg-[#19212e] text-slate-100 shadow-xs'
                          : 'bg-transparent text-slate-400 hover:bg-slate-800/60 hover:text-slate-100'
                      }`}
                    >
                      {g.title}
                      {groupDirty && <span className="ml-1 font-bold text-amber-400">*</span>}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {visibleGroups.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 bg-[#111722] px-4 py-8 text-center text-sm text-slate-400">
              No settings match &ldquo;{search}&rdquo;.
            </div>
          ) : null}

          <div className="space-y-6">
            {visibleGroups.map((group) => (
              <div key={group.id} className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="m-0 text-sm font-semibold text-slate-100">{group.title}</h3>
                    <p className="m-0 mt-0.5 text-xs text-slate-400">{group.description}</p>
                  </div>
                  <InlineConfirmButton
                    variant="secondary"
                    label="Reset section to defaults"
                    confirmLabel="Confirm reset"
                    busy={saving}
                    onConfirm={() => handleResetGroup(group)}
                  />
                </div>

                <div className="overflow-x-auto rounded-lg border border-slate-800">
                  <table className="w-full min-w-[680px] border-collapse text-left text-sm">
                    <thead>
                      <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        <th className="w-[34%] px-4 py-2.5">Setting</th>
                        <th className="w-[46%] px-4 py-2.5">Value</th>
                        <th className="w-[20%] px-4 py-2.5">Default / Source</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                      {group.fields.map((field) => {
                        const key = field.key;
                        if (field.is_secret) {
                          const status = data.secrets[key] ?? {
                            configured: false,
                            masked: null,
                            source: 'unset',
                          };
                          const pending = draftSecrets[key];
                          const revealed = Boolean(revealedSecrets[key]);
                          const badgeStatus = status.configured ? 'READY' : 'DISABLED';
                          const badgeLabel =
                            status.source === 'db'
                              ? `Saved (${status.masked})`
                              : status.source === 'env'
                                ? `Env (${status.masked})`
                                : 'Not set';

                          return (
                            <tr key={key} className="hover:bg-slate-800/40">
                              <td className="px-4 py-3 align-middle">
                                <div className="flex items-center gap-1.5 font-medium text-slate-100">
                                  <IconLock className="h-3.5 w-3.5 text-slate-400" />
                                  {humanizeKey(key)}
                                </div>
                                <div className="mt-0.5 font-mono text-[11px] text-slate-400">{key}</div>
                              </td>
                              <td className="px-4 py-3 align-middle">
                                <div className="flex items-center gap-1.5">
                                  <input
                                    type={revealed ? 'text' : 'password'}
                                    value={pending ?? ''}
                                    placeholder={
                                      status.configured
                                        ? `Configured (${status.masked}) — enter new key to replace`
                                        : 'Enter API key / secret'
                                    }
                                    onChange={(e) =>
                                      setDraftSecrets((prev) => ({ ...prev, [key]: e.target.value }))
                                    }
                                    className={`${inputCls} flex-1 font-mono`}
                                  />
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setRevealedSecrets((prev) => ({ ...prev, [key]: !prev[key] }))
                                    }
                                    aria-label={revealed ? `Hide ${key}` : `Show ${key}`}
                                    className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-[#19212e] px-2.5 py-1.5 text-xs font-medium text-slate-300 transition hover:bg-slate-800"
                                  >
                                    {revealed ? <IconEyeOff /> : <IconEye />}
                                    {revealed ? 'Hide' : 'Show'}
                                  </button>
                                  {status.source === 'db' && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setDraftSecrets((prev) => ({ ...prev, [key]: '' }))
                                      }
                                      className="rounded-lg border border-slate-800 bg-[#19212e] px-2.5 py-1.5 text-xs font-medium text-rose-400 transition hover:bg-rose-500/15"
                                    >
                                      Clear
                                    </button>
                                  )}
                                </div>
                                {pending === '' && (
                                  <div className="mt-1 text-[11px] font-medium text-amber-400">
                                    Will clear stored secret on save
                                  </div>
                                )}
                              </td>
                              <td className="px-4 py-3 align-middle">
                                <StatusBadge status={badgeStatus} label={badgeLabel} />
                              </td>
                            </tr>
                          );
                        }

                        const val = draftValues[key];
                        const defVal = data.defaults[key];

                        let control: React.ReactNode;
                        if (field.type === 'model_rpm_map') {
                          const mapVal =
                            val && typeof val === 'object' && !Array.isArray(val)
                              ? (val as Record<string, number>)
                              : {};
                          control = (
                            <ModelRpmMapEditor
                              value={mapVal}
                              defaultRpm={Number(draftValues.ai_default_rpm ?? 15)}
                              activeModel={String(draftValues.ai_model ?? '')}
                              onChange={(next) => setVal(key, next)}
                            />
                          );
                        } else if (key === 'ai_model') {
                          const activeProv = String(draftValues.ai_provider ?? 'none');
                          control = (
                            <ModelSelectField
                              value={String(val ?? '')}
                              options={data.ai_models[activeProv] ?? []}
                              onChange={(next) => setVal(key, next)}
                            />
                          );
                        } else if (key === 'vlm_model') {
                          const activeVlmProv = String(draftValues.vlm_provider ?? 'mock');
                          control = (
                            <ModelSelectField
                              value={String(val ?? '')}
                              options={data.vlm_models[activeVlmProv] ?? []}
                              onChange={(next) => setVal(key, next)}
                            />
                          );
                        } else if (key in TASK_MODEL_PROVIDER_MAP) {
                          const provKey = TASK_MODEL_PROVIDER_MAP[key];
                          const taskProv = String(
                            draftValues[provKey] || draftValues.ai_provider || 'none',
                          );
                          control = (
                            <ModelSelectField
                              value={String(val ?? '')}
                              options={data.ai_models[taskProv] ?? []}
                              onChange={(next) => setVal(key, next)}
                            />
                          );
                        } else if (field.type === 'boolean') {
                          const checked = Boolean(val);
                          control = (
                            <button
                              type="button"
                              role="switch"
                              aria-checked={checked}
                              onClick={() => setVal(key, !checked)}
                              className="inline-flex items-center gap-2.5 border-0 bg-transparent p-0 text-xs focus-visible:outline-2 focus-visible:outline-blue-600"
                            >
                              <span
                                className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors ${
                                  checked ? 'bg-blue-600' : 'bg-slate-700'
                                }`}
                              >
                                <span
                                  className={`inline-block h-4 w-4 translate-y-0.5 rounded-full bg-[#19212e] shadow-xs transition-transform ${
                                    checked ? 'translate-x-4.5' : 'translate-x-0.5'
                                  }`}
                                />
                              </span>
                              <span className="font-mono text-xs text-slate-300">
                                {checked ? 'enabled' : 'disabled'}
                              </span>
                            </button>
                          );
                        } else if (field.type === 'select' && field.options) {
                          control = (
                            <select
                              value={String(val ?? '')}
                              onChange={(e) => setVal(key, e.target.value)}
                              className={inputCls}
                            >
                              {field.options.map((opt) => (
                                <option key={opt} value={opt}>
                                  {opt === '' ? '(none / per-knob)' : opt}
                                </option>
                              ))}
                            </select>
                          );
                        } else if (field.type === 'number') {
                          control = (
                            <input
                              type="number"
                              step="any"
                              value={val === null || val === undefined ? '' : String(val)}
                              onChange={(e) => {
                                const raw = e.target.value;
                                setVal(key, raw === '' ? '' : Number(raw));
                              }}
                              className={`${inputCls} font-mono`}
                            />
                          );
                        } else if (field.type === 'color') {
                          control = (
                            <div className="flex items-center gap-2">
                              <input
                                type="color"
                                value={String(val ?? '#FFFFFF')}
                                onChange={(e) => setVal(key, e.target.value)}
                                className="h-8 w-11 cursor-pointer rounded border border-slate-800 bg-[#19212e] p-0.5"
                              />
                              <input
                                type="text"
                                value={String(val ?? '')}
                                onChange={(e) => setVal(key, e.target.value)}
                                className={`${inputCls} flex-1 font-mono`}
                              />
                            </div>
                          );
                        } else {
                          control = (
                            <input
                              type="text"
                              value={val === null || val === undefined ? '' : String(val)}
                              placeholder="(empty)"
                              onChange={(e) => setVal(key, e.target.value)}
                              className={inputCls}
                            />
                          );
                        }

                        return (
                          <tr key={key} className="hover:bg-slate-800/40">
                            <td className="px-4 py-3 align-middle">
                              <div className="font-medium text-slate-100">{humanizeKey(key)}</div>
                              <div className="mt-0.5 font-mono text-[11px] text-slate-400">{key}</div>
                            </td>
                            <td className="px-4 py-3 align-middle">{control}</td>
                            <td className="px-4 py-3 align-middle">
                              <div className="font-mono text-[11px] text-slate-400">
                                default:{' '}
                                {field.type === 'model_rpm_map'
                                  ? '(per-model)'
                                  : defVal === null || defVal === undefined || defVal === ''
                                    ? '(empty)'
                                    : String(defVal)}
                              </div>
                              {field.overridden && (
                                <div className="mt-1">
                                  <StatusBadge status="ready" label="DB override" />
                                </div>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </SectionCard>
  );
}
