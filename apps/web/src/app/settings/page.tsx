'use client';

import { useState } from 'react';
import { useApi } from '@/lib/api';
import { BrandingSection } from './_components/branding-section';
import { RuntimeSettingsSection } from './_components/runtime-settings-section';
import { BackendServerSection } from './_components/server-section';
import { StorageSection, type StorageStats } from './_components/storage-section';
import {
  EffectiveRenderCard,
  GeneralHealthCard,
  RenderPresetsSection,
  type Health,
  type RenderProfile,
  type RenderSettings,
} from './_components/system-render-section';
import { TransitionsSection } from './_components/transitions-section';
import { IconRefresh } from './_components/ui';

const SECTION_LINKS = [
  { id: 'section-server', label: 'Server' },
  { id: 'section-runtime', label: 'Runtime & API Keys' },
  { id: 'section-branding', label: 'Branding' },
  { id: 'section-logo-assets', label: 'Logo Assets' },
  { id: 'section-transitions', label: 'Transitions' },
  { id: 'section-storage', label: 'Storage' },
  { id: 'section-system', label: 'System' },
  { id: 'section-rendering', label: 'Rendering' },
  { id: 'section-presets', label: 'Presets' },
] as const;

export default function SettingsPage() {
  const health = useApi<Health>('/health');
  const storage = useApi<StorageStats>('/storage/stats');
  const render = useApi<RenderSettings>('/settings/render');
  const profiles = useApi<RenderProfile[]>('/render/profiles');
  const [refreshSignal, setRefreshSignal] = useState(0);
  const [refreshing, setRefreshing] = useState(false);

  const refreshAll = async () => {
    setRefreshing(true);
    try {
      setRefreshSignal((n) => n + 1);
      await Promise.all([
        health.refresh(),
        storage.refresh(),
        render.refresh(),
        profiles.refresh(),
      ]);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div className="settings-dashboard min-h-screen text-slate-100">
      <div className="mx-auto max-w-[1360px] space-y-6 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        {/* Page Header */}
        <header className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-6">
          <div className="min-w-0 space-y-1.5">
            <h1 className="m-0 text-2xl font-semibold tracking-tight text-slate-100">
              Settings
            </h1>
            <p className="m-0 max-w-2xl text-sm text-slate-400">
              Manage backend connectivity, AI providers, encrypted API keys, TTS, captions, channel branding, transitions, storage, and rendering profiles.
            </p>
          </div>
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => void refreshAll()}
              disabled={refreshing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-[#19212e] px-3.5 py-2 text-xs font-medium text-slate-300 shadow-2xs transition hover:border-slate-700 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-blue-600 disabled:opacity-50"
            >
              <IconRefresh
                className={`h-3.5 w-3.5 text-slate-400 ${refreshing ? 'animate-spin' : ''}`}
              />
              Refresh
            </button>
          </div>
        </header>

        {/* Sticky Section Anchor Navigation */}
        <nav
          aria-label="Settings sections"
          className="sticky top-3 z-20 flex items-center gap-1.5 overflow-x-auto rounded-xl border border-slate-800/90 bg-[#111722]/95 px-2.5 py-2 shadow-xs backdrop-blur-sm"
        >
          {SECTION_LINKS.map((item) => (
            <a
              key={item.id}
              href={`#${item.id}`}
              className="shrink-0 rounded-lg px-3 py-1.5 text-xs font-medium text-slate-400 no-underline transition hover:bg-slate-800 hover:text-slate-100 hover:no-underline focus-visible:outline-2 focus-visible:outline-blue-600"
            >
              {item.label}
            </a>
          ))}
        </nav>

        {/* A. Backend Server URL */}
        <BackendServerSection />

        {/* B. Runtime Settings & API Keys */}
        <RuntimeSettingsSection
          onSaved={() => void refreshAll()}
          refreshSignal={refreshSignal}
        />

        {/* C & D. Channel Branding & Watermark + Logo Asset Management */}
        <BrandingSection refreshSignal={refreshSignal} />

        {/* E. Motion-Aware Transitions */}
        <TransitionsSection refreshSignal={refreshSignal} />

        {/* F. Storage Management & Cleanup */}
        <StorageSection
          stats={storage.data}
          loading={storage.loading}
          error={storage.error}
          onRefresh={() => void storage.refresh()}
        />

        {/* G & H. General Health + Effective FFmpeg Render Settings */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <GeneralHealthCard
            health={health.data}
            loading={health.loading}
            error={health.error}
            onRetry={() => void health.refresh()}
          />
          <EffectiveRenderCard
            render={render.data}
            loading={render.loading}
            error={render.error}
            onRetry={() => void render.refresh()}
          />
        </div>

        {/* I. Render Presets */}
        <RenderPresetsSection
          profiles={profiles.data}
          loading={profiles.loading}
          error={profiles.error}
          onRetry={() => void profiles.refresh()}
        />
      </div>
    </div>
  );
}
