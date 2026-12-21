'use client';

import { useRef, useState, type DragEvent } from 'react';
import { uploadWithProgress, useApi } from '@/lib/api';
import { humanize } from '@/components/ui';
import {
  IconSpinner,
  IconUpload,
  IconVolume,
  IconX,
  LightErrorState,
  LightLoading,
  SectionCard,
  StatusBadge,
} from './ui-primitives';
import { formatBytes, type VoiceInfo } from './types';

function FileDropZone({
  label,
  accept,
  hint,
  file,
  onFileChange,
  validationError,
  disabled,
  required,
}: {
  label: string;
  accept: string;
  hint: string;
  file: File | null;
  onFileChange: (file: File | null) => void;
  validationError?: string | null;
  disabled?: boolean;
  required?: boolean;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    if (disabled) return;
    const dropped = e.dataTransfer.files?.[0] ?? null;
    if (dropped) onFileChange(dropped);
  }

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="font-semibold text-slate-200">
          {label}
          {required ? <span className="ml-1 text-rose-500">*</span> : <span className="ml-1 font-normal text-slate-400">(optional)</span>}
        </span>
        <span className="font-mono text-[11px] text-slate-400">{accept}</span>
      </div>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
        className={`flex flex-col justify-between gap-3 rounded-xl border border-dashed p-4 transition ${
          validationError
            ? 'border-rose-500/40 bg-rose-500/10'
            : dragging
              ? 'border-blue-500 bg-blue-500/10'
              : file
                ? 'border-slate-700 bg-[#111722]/70'
                : 'border-slate-700 bg-[#19212e] hover:border-slate-600 hover:bg-slate-800/30'
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept={accept}
          aria-label={label}
          disabled={disabled}
          className="sr-only"
          onChange={(e) => {
            onFileChange(e.target.files?.[0] ?? null);
            e.target.value = '';
          }}
        />

        {file ? (
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="truncate font-mono text-xs font-medium text-slate-100" title={file.name}>
                {file.name}
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                {formatBytes(file.size)}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                disabled={disabled}
                onClick={() => inputRef.current?.click()}
                className="rounded-md border border-slate-800 bg-[#19212e] px-2.5 py-1 text-xs font-medium text-slate-300 transition hover:bg-slate-800 disabled:opacity-50"
              >
                Change
              </button>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onFileChange(null)}
                aria-label={`Remove ${file.name}`}
                className="rounded-md border border-slate-800 bg-[#19212e] p-1 text-slate-400 transition hover:bg-slate-800 hover:text-slate-300 disabled:opacity-50"
              >
                <IconX className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 text-xs text-slate-400">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-800 bg-[#111722] text-slate-400">
                <IconUpload className="h-4 w-4" />
              </span>
              <span>{hint}</span>
            </div>
            <button
              type="button"
              disabled={disabled}
              onClick={() => inputRef.current?.click()}
              className="rounded-lg border border-slate-800 bg-[#19212e] px-3 py-1.5 text-xs font-medium text-slate-300 shadow-2xs transition hover:border-slate-700 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-blue-600 disabled:opacity-50"
            >
              Browse file
            </button>
          </div>
        )}
      </div>

      {validationError && (
        <p className="m-0 text-xs text-rose-400">{validationError}</p>
      )}
    </div>
  );
}

export function VoicesSection({ refreshSignal }: { refreshSignal: number }) {
  const voices = useApi<VoiceInfo[]>(`/render/voices?_r=${refreshSignal}`);
  const [modelFile, setModelFile] = useState<File | null>(null);
  const [sidecarFile, setSidecarFile] = useState<File | null>(null);
  const [replace, setReplace] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progressPct, setProgressPct] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const modelValidationError =
    modelFile && !modelFile.name.toLowerCase().endsWith('.onnx')
      ? 'Voice model must be a *.onnx file.'
      : null;

  const expectedSidecar =
    modelFile && modelFile.name.toLowerCase().endsWith('.onnx')
      ? `${modelFile.name.slice(0, -'.onnx'.length)}.onnx.json`
      : null;

  const sidecarValidationError =
    sidecarFile && !sidecarFile.name.toLowerCase().endsWith('.json')
      ? 'Config sidecar must be a *.onnx.json file.'
      : sidecarFile && expectedSidecar && sidecarFile.name !== expectedSidecar
        ? `Config file must be named "${expectedSidecar}" to match the model.`
        : null;

  const hasValidationError = Boolean(modelValidationError || sidecarValidationError);

  async function upload() {
    if (!modelFile || hasValidationError) return;
    setBusy(true);
    setError(null);
    setDone(null);
    setProgressPct(0);
    const form = new FormData();
    form.append('model_file', modelFile, modelFile.name);
    if (sidecarFile) form.append('config_file', sidecarFile, sidecarFile.name);
    try {
      await uploadWithProgress(
        `/render/voices${replace ? '?replace=true' : ''}`,
        form,
        (sent, total) =>
          setProgressPct(Math.round((sent / Math.max(total, 1)) * 100)),
      );
      setDone(`Voice installed from ${modelFile.name}.`);
      setModelFile(null);
      setSidecarFile(null);
      setProgressPct(null);
      void voices.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Upload failed.');
      setProgressPct(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
      {/* F. Narration Voices */}
      <div className="xl:col-span-2">
        <SectionCard
          title="Narration Voices (Piper TTS)"
          subtitle="Installed local ONNX and configured TTS voice models for Shorts narration"
          right={
            voices.data ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-800 bg-slate-800 px-2.5 py-0.5 font-mono text-xs font-medium text-slate-300">
                <IconVolume className="h-3.5 w-3.5 text-slate-400" />
                {voices.data.length} installed
              </span>
            ) : null
          }
        >
          {voices.loading && voices.data === null ? (
            <LightLoading label="Loading narration voices…" />
          ) : voices.error && voices.data === null ? (
            <LightErrorState error={voices.error} onRetry={() => void voices.refresh()} />
          ) : voices.data && voices.data.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 bg-[#111722]/70 px-4 py-8 text-center text-sm text-slate-400">
              No narration voices installed yet. Upload a Piper <code className="font-mono text-xs">.onnx</code> model to get started.
            </div>
          ) : voices.data ? (
            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full min-w-[600px] border-collapse text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-800 bg-[#111722] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    <th className="px-4 py-3">Voice</th>
                    <th className="px-4 py-3">Voice ID</th>
                    <th className="px-4 py-3">Language</th>
                    <th className="px-4 py-3">Quality</th>
                    <th className="px-4 py-3 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-[#19212e]">
                  {voices.data.map((v) => (
                    <tr key={v.id} className="transition-colors hover:bg-slate-800/40">
                      <td className="px-4 py-3 align-middle">
                        <div className="font-medium text-slate-100">{v.label}</div>
                        {v.provider && (
                          <div className="mt-0.5 text-[11px] text-slate-400">
                            {humanize(v.provider)}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 align-middle">
                        <code className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                          {v.id}
                        </code>
                      </td>
                      <td className="px-4 py-3 align-middle">
                        {v.language ? (
                          <span className="inline-flex rounded-md border border-slate-800 bg-[#111722] px-2 py-0.5 font-mono text-xs font-medium text-slate-300">
                            {v.language.toUpperCase()}
                          </span>
                        ) : v.supported_languages && v.supported_languages.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {v.supported_languages.map((lang) => (
                              <span
                                key={lang}
                                className="inline-flex rounded-md border border-slate-800 bg-[#111722] px-2 py-0.5 font-mono text-xs font-medium text-slate-300"
                              >
                                {lang.toUpperCase()}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3 align-middle text-xs text-slate-300">
                        {v.quality ? humanize(v.quality) : '—'}
                      </td>
                      <td className="px-4 py-3 text-right align-middle">
                        {v.is_default ? (
                          <StatusBadge status="ready" label="Default" />
                        ) : (
                          <StatusBadge status="unknown" label="Available" />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </SectionCard>
      </div>

      {/* G. Upload Piper Models */}
      <div className="xl:col-span-1">
        <SectionCard
          title="Upload Piper Models"
          subtitle="Install a local .onnx voice and its JSON config"
        >
          <div className="space-y-4">
            <FileDropZone
              label="Model File"
              accept=".onnx"
              hint="Drop *.onnx voice model or browse"
              file={modelFile}
              onFileChange={(f) => {
                setModelFile(f);
                setError(null);
                setDone(null);
              }}
              validationError={modelValidationError}
              disabled={busy}
              required
            />

            <FileDropZone
              label="Configuration Sidecar"
              accept=".json"
              hint={
                expectedSidecar
                  ? `Drop ${expectedSidecar} or browse`
                  : 'Drop *.onnx.json sidecar or browse'
              }
              file={sidecarFile}
              onFileChange={(f) => {
                setSidecarFile(f);
                setError(null);
                setDone(null);
              }}
              validationError={sidecarValidationError}
              disabled={busy}
            />

            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-slate-800 bg-[#111722]/70 p-3 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={replace}
                disabled={busy}
                onChange={(e) => setReplace(e.target.checked)}
                className="mt-0.5 rounded border-slate-700 text-blue-400 focus:ring-blue-500"
              />
              <span>
                <span className="font-medium text-slate-100">Replace existing voice</span>
                <span className="block text-[11px] text-slate-400">
                  Overwrite if a voice with the same ID is already installed.
                </span>
              </span>
            </label>

            {busy && progressPct !== null && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>Uploading model…</span>
                  <span className="font-mono font-medium tabular-nums">{progressPct}%</span>
                </div>
                <div
                  className="h-2 w-full overflow-hidden rounded-full bg-slate-800"
                  role="progressbar"
                  aria-valuenow={progressPct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className="h-full rounded-full bg-blue-600 transition-all duration-150"
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300"
              >
                {error}
              </div>
            )}

            {done && (
              <div
                role="status"
                className="rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3 py-2.5 text-xs text-emerald-300"
              >
                {done}
              </div>
            )}

            <button
              type="button"
              onClick={() => void upload()}
              disabled={busy || !modelFile || hasValidationError}
              className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-blue-600 px-4 py-2.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-400"
            >
              {busy ? (
                <>
                  <IconSpinner className="h-3.5 w-3.5 animate-spin" />
                  Uploading{progressPct !== null ? ` (${progressPct}%)` : '…'}
                </>
              ) : (
                <>
                  <IconUpload className="h-3.5 w-3.5" />
                  Install Voice Model
                </>
              )}
            </button>
          </div>
        </SectionCard>
      </div>
    </div>
  );
}
