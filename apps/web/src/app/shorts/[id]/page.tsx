import ShortDetailClient from "./client";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

type Short = {
  id: string;
  project_id: string;
  candidate_id: string;
  status: string;
  error: string | null;
  narration: Record<string, unknown> | null;
  output_path: string | null;
  narration_fingerprint: string | null;
  tts_fingerprint: string | null;
  audio_fingerprint: string | null;
  render_fingerprint: string | null;
  meta: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export default async function ShortDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  let short: Short | null = null;
  try {
    const res = await fetch(`${API}/shorts/${id}`, { cache: "no-store" });
    if (res.ok) short = (await res.json()) as Short;
  } catch {
    // API offline — render with a client that will retry on its own
  }
  if (!short) {
    return (
      <div style={{ padding: 24 }}>
        <h2>Short {id}</h2>
        <p className="placeholder">
          Short not found or the API is offline.
        </p>
      </div>
    );
  }
  return <ShortDetailClient shortId={id} initialShort={short as never} />;
}
