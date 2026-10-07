"use client";

import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

type YouTubeStatus = {
  status: string;
  channel_id?: string | null;
  channel_title?: string | null;
  channel_thumbnail_url?: string | null;
  connected_at?: string | null;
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

export default function SettingsPage() {
  const [yt, setYt] = useState<YouTubeStatus | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    void api<YouTubeStatus>("/youtube/status")
      .then(setYt)
      .catch(() => setYt({ status: "disconnected" }));
  }, []);

  useEffect(() => {
    load();
    // The OAuth callback redirects here with ?youtube=ok|error.
    const params = new URLSearchParams(window.location.search);
    const result = params.get("youtube");
    if (result === "ok") setMsg("YouTube connected.");
    else if (result === "error")
      setError(`YouTube connect failed: ${params.get("reason") ?? "unknown"}`);
  }, [load]);

  async function connect() {
    setBusy(true);
    setError(null);
    try {
      const { auth_url } = await api<{ auth_url: string }>("/youtube/connect");
      // The consent screen is Google's (or the fake callback in dev mode).
      window.location.href = auth_url;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    setError(null);
    try {
      await api("/youtube/disconnect", { method: "POST" });
      setMsg("Disconnected.");
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1>Settings</h1>

      <section id="youtube" style={{ marginBottom: 32 }}>
        <h2>YouTube</h2>
        {!yt && <p style={{ color: "#888" }}>Loading…</p>}
        {yt && (
          <div
            style={{
              border: "1px solid #ddd",
              borderRadius: 6,
              padding: 16,
              maxWidth: 480,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <div style={{ fontSize: 14 }}>
              Connected:{" "}
              <b style={{ color: yt.status === "connected" ? "green" : "#a60" }}>
                {yt.status === "connected" ? "Yes" : "No"}
              </b>
            </div>
            {yt.status === "connected" && (
              <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
                {yt.channel_thumbnail_url && (
                  /* eslint-disable-next-line @next/next/no-img-element */
                  <img
                    src={yt.channel_thumbnail_url}
                    alt=""
                    width={48}
                    height={48}
                    style={{ borderRadius: 24 }}
                  />
                )}
                <div style={{ fontSize: 13 }}>
                  <div>
                    <b>{yt.channel_title}</b>
                  </div>
                  <div style={{ color: "#666" }}>{yt.channel_id}</div>
                  {yt.connected_at && (
                    <div style={{ color: "#888" }}>
                      since {new Date(yt.connected_at).toLocaleString()}
                    </div>
                  )}
                </div>
              </div>
            )}
            <div style={{ display: "flex", gap: 8 }}>
              {yt.status !== "connected" ? (
                <button onClick={connect} disabled={busy}>
                  Connect YouTube
                </button>
              ) : (
                <button onClick={disconnect} disabled={busy}>
                  Disconnect
                </button>
              )}
            </div>
            {msg && <p style={{ color: "green", fontSize: 13 }}>{msg}</p>}
            {error && (
              <p style={{ color: "crimson", fontSize: 13 }}>{error}</p>
            )}
          </div>
        )}
        <p style={{ fontSize: 12, color: "#888", marginTop: 8, maxWidth: 560 }}>
          Tokens are stored encrypted on the server only (never in the
          browser). OAuth requires a Google Cloud client configured via
          SSF_YT_* environment variables.
        </p>
      </section>

      <p className="placeholder">
        Other settings (storage paths, AI provider config, worker settings)
        live in environment variables (see <code>.env.example</code>).
      </p>
    </>
  );
}
