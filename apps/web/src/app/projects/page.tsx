"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

type Project = {
  id: string;
  name: string;
  status: string;
  storage_path: string;
};

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await fetch(`${API}/projects/`, { cache: "no-store" });
      if (!res.ok) throw new Error(`API returned ${res.status}`);
      setProjects((await res.json()) as Project[]);
      setError(null);
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function create() {
    setError(null);
    try {
      const res = await fetch(`${API}/projects/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          `${res.status}: ${(body as { detail?: string }).detail ?? "failed"}`,
        );
      }
      setName("");
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <>
      <h1>Projects</h1>
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <input
          placeholder="New project name"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <button onClick={() => void create()} disabled={!name}>
          Create
        </button>
      </div>
      {error && <p style={{ color: "crimson" }}>{error}</p>}
      {projects.length === 0 && <p>No projects yet.</p>}
      <ul>
        {projects.map((p) => (
          <li key={p.id} style={{ marginBottom: 6 }}>
            <Link href={`/projects/${p.id}`}>{p.name}</Link>{" "}
            <span style={{ fontSize: 13, opacity: 0.7 }}>({p.status})</span>
          </li>
        ))}
      </ul>
    </>
  );
}
