"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

type Project = { id: string; name: string };

type Short = {
  id: string;
  candidate_id: string;
  source_id: string;
  status: string;
  error: string | null;
  output_path: string | null;
  narration: Record<string, unknown> | null;
  meta: {
    validation?: Record<string, unknown>;
    captions?: {
      enabled?: boolean;
      source?: string;
      caption_count?: number;
      ass_path?: string;
      srt_path?: string;
      word_timing_derived?: boolean;
      resolved_font?: string;
    };
    thumbnail?: {
      generated?: boolean;
      path?: string;
      strategy?: string;
      width?: number;
      height?: number;
    };
  } | null;
  review?: {
    status: string;
    reviewer: string;
    approved_at?: string | null;
  } | null;
  version?: {
    version_number: number;
    parent_short_id: string | null;
    lineage: string[];
  } | null;
  created_at: string;
};

const REVIEW_LABEL: Record<string, string> = {
  ready_for_review: "Ready",
  reviewing: "In Review",
  needs_changes: "Needs Changes",
  approved: "Approved",
  rejected: "Rejected",
};

const REVIEW_COLOR: Record<string, string> = {
  ready_for_review: "#888",
  reviewing: "#f90",
  needs_changes: "#c60",
  approved: "green",
  rejected: "crimson",
};

const baseName = (p?: string) => (p ? p.split("/").pop() ?? p : "—");

const TERMINAL = ["completed", "failed", "cancelled"];

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, init);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(
      `${res.status}: ${(body as { detail?: string }).detail ?? "request failed"}`,
    );
  }
  return body as T;
}

export default function ShortsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [shorts, setShorts] = useState<Short[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api<Project[]>("/projects/")
      .then(setProjects)
      .catch((e) => setError(String(e)));
  }, []);

  const refresh = useCallback(async () => {
    if (!projectId) {
      setShorts([]);
      return;
    }
    try {
      setShorts(
        await api<Short[]>(`/shorts/?project_id=${encodeURIComponent(projectId)}`),
      );
      setError(null);
    } catch (e) {
      setError(String(e));
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Poll while any short is in-flight.
  useEffect(() => {
    if (!shorts.some((s) => !TERMINAL.includes(s.status))) return;
    const t = setInterval(() => void refresh(), 2000);
    return () => clearInterval(t);
  }, [shorts, refresh]);

  return (
    <div>
      <h1>Shorts</h1>
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <select
          value={projectId}
          onChange={(e) => setProjectId(e.target.value)}
          style={{ minWidth: 260 }}
        >
          <option value="">Select a project…</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <button onClick={() => void refresh()}>Refresh</button>
      </div>
      {error && <p style={{ color: "crimson" }}>{error}</p>}
      {!projectId && <p>Pick a project to list its shorts.</p>}
      {projectId && shorts.length === 0 && (
        <p>
          No shorts yet. Request one from a project page: open a finished
          moment run and press “Render short” on a selected candidate.
        </p>
      )}
      {shorts.length > 0 && (
        <table style={{ fontSize: 13, width: "100%" }}>
          <thead>
            <tr>
              <th align="left">Short</th>
              <th align="left">Status</th>
              <th align="left">Review</th>
              <th align="left">Version</th>
              <th align="left">Narration</th>
              <th align="left">Output</th>
              <th align="left">Captions</th>
              <th align="left">Thumbnail</th>
              <th align="left">Error</th>
            </tr>
          </thead>
          <tbody>
            {shorts.map((s) => {
              const origin = (s.narration as { origin?: string } | null)
                ?.origin;
              const validation = s.meta?.validation;
              const captions = s.meta?.captions;
              const thumbnail = s.meta?.thumbnail;
              return (
                <tr key={s.id}>
                  <td>
                    <Link href={`/shorts/${s.id}`}>{s.id.slice(0, 8)}…</Link>
                  </td>
                  <td>
                    <b>{s.status}</b>
                  </td>
                  <td>
                    {s.review ? (
                      <span
                        style={{
                          color: REVIEW_COLOR[s.review.status] ?? "#888",
                          fontWeight: "bold",
                        }}
                      >
                        {REVIEW_LABEL[s.review.status] ?? s.review.status}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>{s.version ? `v${s.version.version_number}` : "v1"}</td>
                  <td>{origin ?? "—"}</td>
                  <td style={{ maxWidth: 360 }}>
                    {s.output_path ?? ""}
                    {validation
                      ? ` (${JSON.stringify(validation)})`
                      : ""}
                  </td>
                  <td>
                    {captions ? (
                      <span title={captions.srt_path ?? ""}>
                        ON · {captions.source ?? "?"} ·{" "}
                        {captions.caption_count ?? 0} ·{" "}
                        {baseName(captions.ass_path)}
                      </span>
                    ) : (
                      "OFF"
                    )}
                  </td>
                  <td>
                    {thumbnail ? (
                      <span title={thumbnail.path ?? ""}>
                        {thumbnail.width}×{thumbnail.height} ·{" "}
                        {thumbnail.strategy} · {baseName(thumbnail.path)}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td style={{ maxWidth: 280, color: "crimson" }}>
                    {s.error ?? ""}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
