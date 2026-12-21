export type ProviderInfo = {
  name: string;
  type: string;
  model: string;
  capabilities: string[];
  enabled: boolean;
  health: string;
  priority: number;
  task_overrides: Record<string, string>;
};

export type ModelInfo = {
  provider: string;
  model: string;
  type: string;
  capabilities: string[];
  priority: number;
  enabled: boolean;
  cost_input: number | null;
  cost_output: number | null;
};

export type HealthStatus = {
  provider: string;
  health: string;
  is_healthy: boolean;
  is_degraded: boolean;
  is_unavailable: boolean;
  error?: string | null;
  checked_at?: string | null;
  latency_ms?: number | null;
};

export type RoutingConfig = {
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

export type TaskMap = Record<string, string[]>;

export type VoiceInfo = {
  id: string;
  label: string;
  language: string;
  supported_languages?: string[];
  quality: string;
  provider?: string;
  is_default: boolean;
};

export function healthFor(
  healthMap: Map<string, string>,
  name: string,
): string | undefined {
  return (
    healthMap.get(name) ??
    healthMap.get(name.replace(/^vlm-/, '')) ??
    healthMap.get(`vlm-${name}`)
  );
}

export function capsSatisfied(required: string[], available: string[]): boolean {
  const have = new Set(available);
  return required.every((c) => have.has(c));
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / Math.pow(1024, idx);
  return `${val >= 10 || idx === 0 ? Math.round(val) : val.toFixed(1)} ${units[idx]}`;
}
