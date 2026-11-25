'use client';

import { useEffect, useMemo, useState } from 'react';
import { api, useApi } from '@/lib/api';
import { ActionButton, Badge, Card, ErrorState, Loading } from '@/components/ui';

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
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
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
    return <span className="muted" style={{ fontSize: 12 }}>Select an AI model above to configure its RPM limit.</span>;
  }

  const rpmVal = value[activeModel] ?? defaultRpm;
  const setModelRpm = (rpm: number) => {
    const safe = Number.isFinite(rpm) && rpm >= 1 ? Math.floor(rpm) : 1;
    onChange({ ...value, [activeModel]: safe });
  };

  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
      <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
        {activeModel}
      </span>
      <input
        type="number"
        min={1}
        step={1}
        value={String(rpmVal)}
        onChange={(e) => setModelRpm(Number(e.target.value))}
        style={{ width: 96 }}
      />
      <span className="muted" style={{ fontSize: 11 }}>
        req/min
      </span>
    </div>
  );
}

export function RuntimeSettingsEditor({ onSaved }: { onSaved?: () => void }) {
  const { data, loading, error, refresh, setData } = useApi<RuntimeSettingsPayload>('/settings');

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
      // When switching primary ai_provider, keep ai_model aligned with a supported model if needed.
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

  if (loading && !data) {
    return (
      <Card title="Runtime Settings & API Keys">
        <Loading />
      </Card>
    );
  }
  if (!data) {
    return (
      <Card title="Runtime Settings & API Keys">
        <ErrorState error={error ?? { message: 'Could not load settings.' }} onRetry={() => void refresh()} />
      </Card>
    );
  }

  const query = search.trim().toLowerCase();
  const activeGroup = data.groups.find((g) => g.id === activeGroupId) ?? data.groups[0];
  const visibleGroups = query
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
    <Card
      title="Runtime Settings & API Keys"
      actions={
        <div className="btn-row" style={{ alignItems: 'center' }}>
          {totalDirty > 0 ? (
            <span className="mono" style={{ fontSize: 12, color: '#f59e0b' }}>
              {totalDirty} unsaved
            </span>
          ) : null}
          <button
            type="button"
            className="secondary"
            onClick={handleDiscard}
            disabled={totalDirty === 0 || saving}
          >
            Discard
          </button>
          <ActionButton
            onClick={() => void handleSave()}
            disabled={totalDirty === 0 || saving}
          >
            {saving ? 'Saving…' : 'Save Settings'}
          </ActionButton>
        </div>
      }
    >
      <p className="muted" style={{ marginTop: 0, fontSize: 12 }}>
        Saved in SQLite with Fernet-encrypted API keys and applied immediately to both the API and{' '}
        <span className="mono">ssf-worker</span> without restarting. Bootstrap paths &amp; ports remain in{' '}
        <span className="mono">.env</span>.
      </p>

      {saveErr ? <ErrorState error={{ message: saveErr }} /> : null}
      {saveMsg ? <p style={{ color: '#22c55e', fontSize: 13, marginBottom: 12 }}>{saveMsg}</p> : null}

      <div
        style={{
          display: 'flex',
          gap: 8,
          flexWrap: 'wrap',
          alignItems: 'center',
          marginBottom: 16,
        }}
      >
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Filter settings by name (e.g. model, caption, api_key)…"
          style={{ minWidth: 260, flex: '1 1 260px' }}
        />
      </div>

      {!query ? (
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 16 }}>
          {data.groups.map((g) => {
            const active = g.id === activeGroup?.id;
            const groupDirty = g.fields.some(
              (f) => dirtyValueKeys.includes(f.key) || dirtySecretKeys.includes(f.key),
            );
            return (
              <button
                key={g.id}
                type="button"
                className={active ? '' : 'secondary'}
                onClick={() => setActiveGroupId(g.id)}
                style={{ fontSize: 12, padding: '6px 10px' }}
              >
                {g.title}
                {groupDirty ? ' *' : ''}
              </button>
            );
          })}
        </div>
      ) : null}

      {visibleGroups.length === 0 ? (
        <p className="muted">No settings match &ldquo;{search}&rdquo;.</p>
      ) : null}

      {visibleGroups.map((group) => (
        <div key={group.id} style={{ marginBottom: 24 }}>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 12,
              marginBottom: 10,
              flexWrap: 'wrap',
            }}
          >
            <div>
              <h3 style={{ margin: 0, fontSize: 15 }}>{group.title}</h3>
              <p className="muted" style={{ margin: '2px 0 0', fontSize: 12 }}>
                {group.description}
              </p>
            </div>
            <button
              type="button"
              className="secondary"
              style={{ fontSize: 12 }}
              disabled={saving}
              onClick={() => void handleResetGroup(group)}
            >
              Reset section to defaults
            </button>
          </div>

          <table>
            <thead>
              <tr>
                <th style={{ width: '34%' }}>Setting</th>
                <th style={{ width: '46%' }}>Value</th>
                <th style={{ width: '20%' }}>Default / Source</th>
              </tr>
            </thead>
            <tbody>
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
                    <tr key={key}>
                      <td>
                        <div>{humanizeKey(key)}</div>
                        <div className="mono muted" style={{ fontSize: 11 }}>
                          {key}
                        </div>
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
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
                            style={{ flex: 1 }}
                          />
                          <button
                            type="button"
                            className="secondary"
                            style={{ fontSize: 11, padding: '6px 8px' }}
                            onClick={() =>
                              setRevealedSecrets((prev) => ({ ...prev, [key]: !prev[key] }))
                            }
                          >
                            {revealed ? 'Hide' : 'Show'}
                          </button>
                          {status.source === 'db' ? (
                            <button
                              type="button"
                              className="secondary"
                              style={{ fontSize: 11, padding: '6px 8px' }}
                              onClick={() =>
                                setDraftSecrets((prev) => ({ ...prev, [key]: '' }))
                              }
                            >
                              Clear
                            </button>
                          ) : null}
                        </div>
                        {pending === '' ? (
                          <div style={{ fontSize: 11, color: '#f59e0b', marginTop: 2 }}>
                            Will clear stored secret on save
                          </div>
                        ) : null}
                      </td>
                      <td>
                        <Badge status={badgeStatus} label={badgeLabel} />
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
                  const taskProv = String(draftValues[provKey] || draftValues.ai_provider || 'none');
                  control = (
                    <ModelSelectField
                      value={String(val ?? '')}
                      options={data.ai_models[taskProv] ?? []}
                      onChange={(next) => setVal(key, next)}
                    />
                  );
                } else if (field.type === 'boolean') {
                  control = (
                    <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={Boolean(val)}
                        onChange={(e) => setVal(key, e.target.checked)}
                      />
                      <span className="mono" style={{ fontSize: 12 }}>
                        {Boolean(val) ? 'enabled' : 'disabled'}
                      </span>
                    </label>
                  );
                } else if (field.type === 'select' && field.options) {
                  control = (
                    <select
                      value={String(val ?? '')}
                      onChange={(e) => setVal(key, e.target.value)}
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
                    />
                  );
                } else if (field.type === 'color') {
                  control = (
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                      <input
                        type="color"
                        value={String(val ?? '#FFFFFF')}
                        onChange={(e) => setVal(key, e.target.value)}
                        style={{ width: 44, padding: 2 }}
                      />
                      <input
                        type="text"
                        value={String(val ?? '')}
                        onChange={(e) => setVal(key, e.target.value)}
                        style={{ flex: 1 }}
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
                    />
                  );
                }

                return (
                  <tr key={key}>
                    <td>
                      <div>{humanizeKey(key)}</div>
                      <div className="mono muted" style={{ fontSize: 11 }}>
                        {key}
                      </div>
                    </td>
                    <td>{control}</td>
                    <td className="mono muted" style={{ fontSize: 11 }}>
                      <div>
                        default:{' '}
                        {field.type === 'model_rpm_map'
                          ? '(per-model)'
                          : defVal === null || defVal === undefined || defVal === ''
                            ? '(empty)'
                            : String(defVal)}
                      </div>
                      {field.overridden ? (
                        <Badge status="READY" label="DB override" />
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ))}
    </Card>
  );
}
