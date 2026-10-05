"use client";

import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

type Source = {
  id: string;
  filename: string;
  sha256: string | null;
  size_bytes: number | null;
  duration_s: number | null;
  status: string;
  media_info: Record<string, unknown>;
};

type Stage = {
  stage: string;
  job_id: string | null;
  status: string | null;
  progress: number;
  error: string | null;
  output: Record<string, unknown>;
};

type Analysis = {
  source_id: string;
  source_status: string;
  stages: Stage[];
  artifacts: { id: string; kind: string; size_bytes: number | null }[];
};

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

export default function ProjectDetailClient({ projectId }: { projectId: string }) {
  const [sources, setSources] = useState<Source[]>([]);
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [analyses, setAnalyses] = useState<Record<string, Analysis>>({});

  const refresh = useCallback(async () => {
    try {
      const list = await api<Source[]>(`/sources/project/${projectId}`);
      setSources(list);
      const entries = await Promise.all(
        list.map(async (s) => [
          s.id,
          await api<Analysis>(`/sources/${s.id}/analysis`),
        ] as const),
      );
      setAnalyses(Object.fromEntries(entries));
      setError(null);
    } catch (e) {
      setError(String(e));
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Poll while any stage is active
  useEffect(() => {
    const active = Object.values(analyses).some((a) =>
      a.stages.some((s) => s.status === "PENDING" || s.status === "RUNNING"),
    );
    if (!active) return;
    const t = setInterval(() => void refresh(), 2000);
    return () => clearInterval(t);
  }, [analyses, refresh]);

  async function importSource() {
    setBusy(true);
    setError(null);
    try {
      await api("/sources/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, source_path: path }),
      });
      setPath("");
      await refresh();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function analyze(id: string) {
    setError(null);
    try {
      await api(`/sources/${id}/analyze`, { method: "POST" });
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <div>
      <h2>Sources</h2>
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <input
          style={{ flex: 1 }}
          placeholder="Absolute path to a local video file (e.g. /path/to/video.mp4)"
          value={path}
          onChange={(e) => setPath(e.target.value)}
        />
        <button onClick={() => void importSource()} disabled={busy || !path}>
          {busy ? "Importing…" : "Import video"}
        </button>
        <button onClick={() => void refresh()}>Refresh</button>
      </div>
      {error && <p style={{ color: "crimson" }}>{error}</p>}

      {sources.length === 0 && <p>No sources imported yet.</p>}
      {sources.map((s) => {
        const a = analyses[s.id];
        return (
          <div
            key={s.id}
            style={{
              border: "1px solid #ccc",
              padding: 12,
              marginBottom: 12,
              borderRadius: 6,
            }}
          >
            <h3 style={{ margin: "0 0 4px" }}>{s.filename}</h3>
            <p style={{ fontSize: 13, opacity: 0.8 }}>
              sha256 {s.sha256?.slice(0, 16)}… · {s.size_bytes ?? "?"} bytes ·
              duration {s.duration_s ?? "—"}s · status <b>{s.status}</b>
            </p>
            {s.media_info && Object.keys(s.media_info).length > 0 && (
              <p style={{ fontSize: 13 }}>
                Media:{" "}
                {(s.media_info as { video?: { width?: number; height?: number; codec?: string } }).video
                  ? `${(s.media_info as { video: { codec: string; width: number; height: number } }).video.codec} ${(s.media_info as { video: { width: number } }).video.width}x${(s.media_info as { video: { height: number } }).video.height}`
                  : "no video stream"}
                {" · "}
                audio: {String(
                  (s.media_info as { has_audio?: boolean }).has_audio ?? "?",
                )}
              </p>
            )}
            <button
              onClick={() => void analyze(s.id)}
              disabled={a?.stages.some(
                (st) => st.status === "PENDING" || st.status === "RUNNING",
              )}
            >
              Start analysis
            </button>

            {a && (
              <table style={{ marginTop: 8, fontSize: 13, width: "100%" }}>
                <thead>
                  <tr>
                    <th align="left">Stage</th>
                    <th align="left">Status</th>
                    <th align="left">Progress</th>
                    <th align="left">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {a.stages.map((st) => (
                    <tr key={st.stage}>
                      <td>{st.stage}</td>
                      <td>{st.status ?? "not_started"}</td>
                      <td>
                        {st.status === "RUNNING"
                          ? `${Math.round(st.progress * 100)}%`
                          : ""}
                      </td>
                      <td>
                        {st.error
                          ? `error: ${st.error}`
                          : st.output && Object.keys(st.output).length > 0
                            ? JSON.stringify(st.output)
                            : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {a && a.artifacts.length > 0 && (
              <p style={{ fontSize: 13, opacity: 0.8 }}>
                Artifacts: {a.artifacts.map((ar) => ar.kind).join(", ")}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}
