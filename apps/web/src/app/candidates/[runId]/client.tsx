'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';

import { Badge, Card, Chip, EmptyState, ErrorState, KV, Loading, PageHeader, ScoreBar, Stat } from '@/components/ui';
import { api, fmtDuration, useApi } from '@/lib/api';

/* ── shapes mirrored from routes.py CandidateRunResponse + CandidateResponse ── */

type CandidateRun = {
  id: string;
  project_id: string;
  source_id: string;
  source_sha256: string;
  requirements: Record<string, unknown>;
  requirements_fingerprint: string;
  status: string;
  counts: Record<string, number>;
  error: string | null;
  created_at: string;
  updated_at: string;
};

type Candidate = {
  id: string;
  run_id: string;
  project_id: string;
  source_id: string;
  start_s: number;
  end_s: number;
  duration_s: number;
  transcript_segment_ids: string[];
  scene_ids: string[];
  text: string;
  generation_method?: string;
  status: string;
  signals: Record<string, unknown> | null;
  ai_evaluation: {
    relevance_score?: number;
    content_type_scores?: Record<string, number>;
    hook_strength?: number;
    visual_interest?: number;
    context_completeness?: number;
    novelty?: number;
    narration_fit?: number;
    reasoning?: string;
    evidence_notes?: string;
    recommendation?: string;
    confidence?: number;
  } | null;
  final_score: number | null;
  score_breakdown: {
    weights: Record<string, number>;
    available_signals: Record<string, number>;
    missing_signals: string[];
    visual_interest_source?: string;
    weight_total_used: number;
    base_score: number;
    duplicate_penalty: number;
    final_score: number;
  } | null;
  rank: number | null;
  rejection_reason: string | null;
  created_at: string;
};

/* ── VLM shapes from vlm_routes.py VisionAnalysisResponse ── */

type VLMSemantic = {
  subjects?: Array<{ label: string; confidence: number; claim_type: string }>;
  actions?: Array<{ label: string; confidence: number; claim_type: string }>;
  objects?: Array<{ label: string; confidence: number; claim_type: string }>;
  visual_events?: Array<{ label: string; confidence: number; claim_type: string }>;
  visual_summary?: string;
  setting?: { label: string; confidence: number; claim_type: string };
  tone?: { label: string; confidence: number; claim_type: string };
  uncertainties?: Array<{ note: string }>;
};

type VLMAnalysis = {
  candidate_id: string;
  source_id: string;
  provider: string;
  model: string;
  prompt_id: string;
  prompt_version: number;
  status: string;
  frame_count: number;
  semantic: VLMSemantic | null;
  fingerprint: string | null;
  requirement_match_score: number | null;
  requirement_match_reason: string;
  failure_reason: string | null;
  created_at: string | null;
  vlm_enabled: boolean;
};

type ProvenanceEntry = {
  prompt_id: string;
  prompt_version: number;
  provider: string;
  model: string;
  status: string;
  error?: string;
  created_at?: string;
};



const REC_LABEL: Record<string, string> = {
  strong: 'Strong',
  worth_test: 'Worth testing',
  weak: 'Weak',
  reject: 'Rejected',
};

/** Human-readable label for a confidence threshold. */
function confidenceLabel(c: number): string {
  if (c >= 0.85) return 'Observed (high confidence)';
  if (c >= 0.70) return 'Observed';
  if (c >= 0.50) return 'Inferred (uncertain)';
  return 'Uncertain';
}

/** VLM claim type labels shown in the legend. */
const VLM_LEGEND = (
  <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 4 }}>
    Confidence thresholds: ≥0.85 = <span style={{ color: 'var(--ok)' }}>observed/high</span>,{' '}
    ≥0.70 = <span style={{ color: 'var(--accent)' }}>observed</span>,{' '}
    ≥0.50 = <span style={{ color: 'var(--warn)' }}>inferred</span>,{' '}
    &lt;0.50 = <span style={{ color: 'var(--err)' }}>uncertain</span>.
    Subjects and objects default to observed unless VLM marks otherwise.
  </div>
);

/* ── candidate card ────────────────────────────────────────────────────── */

function CandidateCard({
  c,
  projectId,
  onRender,
}: {
  c: Candidate;
  projectId: string;
  onRender: (id: string) => void;
}) {
  const ev = c.ai_evaluation;
  const provenance = useApi<ProvenanceEntry[]>(
    `/candidate-runs/${c.run_id}/provenance`,
  );
  const vlm = useApi<VLMAnalysis>(
    `/vision/candidates/${encodeURIComponent(c.id)}`,
  );

  const provEntry = provenance.data?.find(
    (p) => p.status === 'completed' && !p.error,
  );

  const renderable =
    c.status === 'selected' || c.status === 'ranked';

  return (
    <Card title={renderable ? `#${c.rank ?? '?'} · ${fmtDuration(c.start_s)}–${fmtDuration(c.end_s)}` : `${fmtDuration(c.start_s)}–${fmtDuration(c.end_s)}`}>
      <div className="grid cols-2">
        {/* left: core info */}
        <div>
          <div className="kv">
            <KV rows={[
              ['Status', <Badge key="st" status={c.status} />],
              ['Duration', fmtDuration(c.duration_s)],
              ['Final score', c.final_score != null ? c.final_score.toFixed(3) : '—'],
              renderable
                ? ['Rendered short', <Link key="lnk" href={`/shorts?project=${projectId}`} style={{ fontSize: 12 }}>See Shorts page</Link>]
                : null,
            ]} />
          </div>

          {ev && (
            <div style={{ marginTop: 12 }}>
              <div className="flex items-center justify-between" style={{ marginBottom: 8 }}>
                <div className="card-title">AI evaluation</div>
                <span className={`badge ${ev.recommendation === 'strong' ? 'ok' : ev.recommendation === 'reject' ? 'err' : ev.recommendation ? 'warn' : 'muted'}`}>
                  {ev.recommendation ? (REC_LABEL[ev.recommendation] ?? ev.recommendation) : 'Unevaluated'}
                </span>
              </div>
              {([
                ['Relevance', ev.relevance_score],
                ['Hook strength', ev.hook_strength],
                ['Visual interest', ev.visual_interest],
                ['Context completeness', ev.context_completeness],
                ['Novelty', ev.novelty],
                ['Narration fit', ev.narration_fit],
                ['Confidence', ev.confidence],
              ] as [string, number | undefined][]).map(([label, val]) => (
                <div key={label} style={{ display: 'grid', gridTemplateColumns: '150px 1fr', gap: 8, alignItems: 'center', marginBottom: 5 }}>
                  <span className="muted" style={{ fontSize: 12 }}>{label}</span>
                  {val != null ? <ScoreBar value={val} label={label} /> : <span className="muted" style={{ fontSize: 12 }}>—</span>}
                </div>
              ))}
              {ev.reasoning && (
                <div style={{ marginTop: 8, fontSize: 12 }}>
                  <span className="muted">Reasoning: </span>
                  <span title={ev.reasoning}>{ev.reasoning.slice(0, 200)}{ev.reasoning.length > 200 ? '…' : ''}</span>
                </div>
              )}
              {ev.evidence_notes && (
                <div style={{ marginTop: 4, fontSize: 12 }}>
                  <span className="muted">Evidence: </span>
                  <span title={ev.evidence_notes}>{ev.evidence_notes.slice(0, 200)}{ev.evidence_notes.length > 200 ? '…' : ''}</span>
                </div>
              )}
            </div>
          )}

          {!ev && (
            <div style={{ marginTop: 12, color: 'var(--muted)', fontSize: 12 }}>
              No AI evaluation recorded yet (status: {c.status}).
            </div>
          )}

          {ev && (
            <div style={{ marginTop: 8, fontSize: 11, color: 'var(--muted)' }}>
              Evaluated by{' '}
              <span className="mono">{provEntry?.provider ?? '?'}</span>
              {provEntry?.model ? <> / <span className="mono">{provEntry.model}</span></> : null}
            </div>
          )}

          {c.rejection_reason && (
            <div className="error-box" style={{ marginTop: 10 }}>
              Rejected: {c.rejection_reason}
            </div>
          )}
        </div>

        {/* right: transcript + VLM */}
        <div>
          <div className="card-title" style={{ marginBottom: 6 }}>Transcript excerpt</div>
          <p
            className="mono"
            style={{
              fontSize: 12,
              background: '#12151b',
              border: '1px solid var(--border)',
              borderRadius: 8,
              padding: '8px 10px',
              maxHeight: 120,
              overflow: 'auto',
              whiteSpace: 'pre-wrap',
              margin: 0,
            }}
          >
            {c.text ? c.text.slice(0, 500) : 'Visual-only candidate (no transcript).'}{c.text.length > 500 ? '…' : ''}
          </p>

          {/* VLM card */}
          {vlm.loading && <div className="loading" style={{ padding: 12 }}>Loading VLM…</div>}
          {vlm.error && (
            <div style={{ color: 'var(--err)', fontSize: 12, marginTop: 8 }}>
              Could not load VLM data.
            </div>
          )}
          {vlm.data && !vlm.loading && (
            <div style={{ marginTop: 12 }}>
              <div className="card-title" style={{ marginBottom: 6 }}>Vision (VLM)</div>
              {!vlm.data.vlm_enabled ? (
                <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                  VLM is disabled (set SSF_VLM_* env vars to enable).
                </div>
              ) : vlm.data.status === 'disabled' ? (
                <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                  VLM is not enabled on this server.
                </div>
              ) : vlm.data.status === 'pending' ? (
                <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                  VLM analysis pending — {vlm.data.frame_count} frames queued.
                </div>
              ) : vlm.data.status === 'failed' ? (
                <div style={{ fontSize: 12, color: 'var(--err)' }}>
                  VLM failed: {vlm.data.failure_reason ?? 'unknown error'}.
                </div>
              ) : vlm.data.semantic ? (
                <>
                  {vlm.data.semantic.visual_summary && (
                    <p style={{ fontSize: 12, marginBottom: 8 }}>
                      <span className="muted">Summary: </span>
                      {vlm.data.semantic.visual_summary}
                    </p>
                  )}
                  {vlm.data.semantic.setting && (
                    <div style={{ fontSize: 12, marginBottom: 4 }}>
                      <span className="muted">Setting: </span>
                      <span className="mono">{vlm.data.semantic.setting.label}</span>
                      {' '}
                      <span style={{ color: vlm.data.semantic.setting.confidence >= 0.85 ? 'var(--ok)' : vlm.data.semantic.setting.confidence >= 0.70 ? 'var(--accent)' : 'var(--warn)' }}>
                        ({confidenceLabel(vlm.data.semantic.setting.confidence)})
                      </span>
                    </div>
                  )}
                  {vlm.data.semantic.tone && (
                    <div style={{ fontSize: 12, marginBottom: 4 }}>
                      <span className="muted">Tone: </span>
                      <span className="mono">{vlm.data.semantic.tone.label}</span>
                      {' '}
                      <span style={{ color: 'var(--warn)' }}>(inferred)</span>
                    </div>
                  )}
                  {vlm.data.semantic.subjects && vlm.data.semantic.subjects.length > 0 && (
                    <div style={{ marginBottom: 4 }}>
                      <span className="muted" style={{ fontSize: 11 }}>Subjects: </span>
                      {vlm.data.semantic.subjects.map((s, i) => (
                        <span
                          key={i}
                          style={{
                            fontSize: 12,
                            fontFamily: 'ui-monospace, monospace',
                            background: '#20242d',
                            borderRadius: 5,
                            padding: '1px 6px',
                            marginRight: 4,
                            color:
                              s.confidence >= 0.85 ? 'var(--ok)' :
                              s.confidence >= 0.70 ? 'var(--accent)' :
                              s.confidence >= 0.50 ? 'var(--warn)' :
                              'var(--err)',
                          }}
                          title={`Confidence ${Math.round(s.confidence * 100)}% · ${s.claim_type}`}
                        >
                          {s.label}
                        </span>
                      ))}
                    </div>
                  )}
                  {vlm.data.semantic.actions && vlm.data.semantic.actions.length > 0 && (
                    <div style={{ marginBottom: 4 }}>
                      <span className="muted" style={{ fontSize: 11 }}>Actions: </span>
                      {vlm.data.semantic.actions.map((a, i) => (
                        <span
                          key={i}
                          style={{
                            fontSize: 12,
                            fontFamily: 'ui-monospace, monospace',
                            background: '#20242d',
                            borderRadius: 5,
                            padding: '1px 6px',
                            marginRight: 4,
                            color:
                              a.confidence >= 0.85 ? 'var(--ok)' :
                              a.confidence >= 0.70 ? 'var(--accent)' :
                              a.confidence >= 0.50 ? 'var(--warn)' :
                              'var(--err)',
                          }}
                          title={`Confidence ${Math.round(a.confidence * 100)}% · ${a.claim_type}`}
                        >
                          {a.label}
                        </span>
                      ))}
                    </div>
                  )}
                  {vlm.data.semantic.objects && vlm.data.semantic.objects.length > 0 && (
                    <div style={{ marginBottom: 4 }}>
                      <span className="muted" style={{ fontSize: 11 }}>Objects: </span>
                      {vlm.data.semantic.objects.map((o, i) => (
                        <span
                          key={i}
                          style={{
                            fontSize: 12,
                            fontFamily: 'ui-monospace, monospace',
                            background: '#20242d',
                            borderRadius: 5,
                            padding: '1px 6px',
                            marginRight: 4,
                            color:
                              o.confidence >= 0.85 ? 'var(--ok)' :
                              o.confidence >= 0.70 ? 'var(--accent)' :
                              o.confidence >= 0.50 ? 'var(--warn)' :
                              'var(--err)',
                          }}
                          title={`Confidence ${Math.round(o.confidence * 100)}% · ${o.claim_type}`}
                        >
                          {o.label}
                        </span>
                      ))}
                    </div>
                  )}
                  {vlm.data.semantic.visual_events && vlm.data.semantic.visual_events.length > 0 && (
                    <div style={{ marginBottom: 4 }}>
                      <span className="muted" style={{ fontSize: 11 }}>Visual events: </span>
                      {vlm.data.semantic.visual_events.map((e, i) => (
                        <span
                          key={i}
                          style={{
                            fontSize: 12,
                            fontFamily: 'ui-monospace, monospace',
                            background: '#20242d',
                            borderRadius: 5,
                            padding: '1px 6px',
                            marginRight: 4,
                            color:
                              e.confidence >= 0.85 ? 'var(--ok)' :
                              e.confidence >= 0.70 ? 'var(--accent)' :
                              e.confidence >= 0.50 ? 'var(--warn)' :
                              'var(--err)',
                          }}
                          title={`Confidence ${Math.round(e.confidence * 100)}% · ${e.claim_type}`}
                        >
                          {e.label}
                        </span>
                      ))}
                    </div>
                  )}
                  {vlm.data.semantic.uncertainties && vlm.data.semantic.uncertainties.length > 0 && (
                    <div style={{ fontSize: 11, color: 'var(--warn)', marginTop: 4 }}>
                      Uncertain: {vlm.data.semantic.uncertainties.map(u => u.note).join('; ')}
                    </div>
                  )}
                  {vlm.data.requirement_match_score != null && (
                    <div style={{ fontSize: 12, marginTop: 6 }}>
                      <span className="muted">Requirement match: </span>
                      {Math.round(vlm.data.requirement_match_score * 100)}%
                      {vlm.data.requirement_match_reason ? ` — ${vlm.data.requirement_match_reason}` : ''}
                    </div>
                  )}
                  <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 4 }}>
                    {vlm.data.frame_count} frames · {vlm.data.provider} / {vlm.data.model}
                  </div>
                  {VLM_LEGEND}
                </>
              ) : (
                <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                  No VLM analysis available for this candidate.
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {renderable && (
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button onClick={() => void onRender(c.id)}>
            Render short
          </button>
        </div>
      )}
    </Card>
  );
}

/* ── page ──────────────────────────────────────────────────────────────── */

export default function CandidateRunClient({ runId }: { runId: string }) {
  const router = useRouter();
  const run = useApi<CandidateRun>(`/candidate-runs/${encodeURIComponent(runId)}`);
  const candidates = useApi<Candidate[]>(
    `/candidate-runs/${encodeURIComponent(runId)}/candidates`,
  );

  const [renderError, setRenderError] = useState<string | null>(null);
  const [rendering, setRendering] = useState<string | null>(null);

  async function renderShort(candidateId: string) {
    setRenderError(null);
    setRendering(candidateId);
    try {
      await api('/shorts/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        json: { candidate_id: candidateId },
      });
      router.push('/shorts');
    } catch (e) {
      setRenderError(e instanceof Error ? e.message : String(e));
    } finally {
      setRendering(null);
    }
  }

  const counts = run.data?.counts ?? {};
  const ranked = (candidates.data?.filter(
    (c) => c.status === 'selected' || c.status === 'ranked',
  ) ?? []).slice().sort(
    (a, b) =>
      (a.rank ?? Number.MAX_SAFE_INTEGER) - (b.rank ?? Number.MAX_SAFE_INTEGER) ||
      (b.final_score ?? 0) - (a.final_score ?? 0),
  );
  const rejected = candidates.data?.filter((c) => c.status === 'rejected') ?? [];
  const other = candidates.data?.filter(
    (c) => c.status !== 'selected' && c.status !== 'ranked' && c.status !== 'rejected',
  ) ?? [];

  return (
    <>
      <PageHeader
        title="Candidate run"
        subtitle={
          run.data
            ? `Moment run · status: ${run.data.status}`
            : 'Loading run…'
        }
        actions={
          run.data ? (
            <Link className="btn secondary" href={`/projects/${run.data.project_id}`}>
              Project
            </Link>
          ) : undefined
        }
      />

      <ErrorState error={run.error} onRetry={run.refresh} />
      {run.loading && !run.data && <Loading label="Loading run…" />}

      {run.data && (
        <>
          <div className="grid stats">
            <Stat value={run.data.status} label="Status" />
            <Stat value={counts.total ?? '—'} label="Total candidates" />
            <Stat value={counts.selected ?? ranked.length} label="Selected / ranked" />
            <Stat value={counts.rejected ?? rejected.length} label="Rejected" />
            {run.data.error && (
              <div style={{ gridColumn: '1 / -1' }}>
                <div className="error-box">{run.data.error}</div>
              </div>
            )}
          </div>

          {renderError && (
            <ErrorState error={{ message: renderError }} />
          )}
        </>
      )}

      {run.data && candidates.data !== null && (
        <>
          {ranked.length > 0 && (
            <>
              <div className="section-gap">
                <h2>Selected / ranked ({ranked.length})</h2>
                {ranked.map((c) => (
                  <div key={c.id} style={{ marginBottom: 12 }}>
                    <CandidateCard
                      c={c}
                      projectId={run.data!.project_id}
                      onRender={renderShort}
                    />
                    {rendering === c.id && (
                      <Loading label="Rendering short…" />
                    )}
                  </div>
                ))}
              </div>
            </>
          )}

          {rejected.length > 0 && (
            <>
              <div className="section-gap">
                <h2>Rejected ({rejected.length})</h2>
                {rejected.map((c) => (
                  <div key={c.id} style={{ marginBottom: 12 }}>
                    <CandidateCard
                      c={c}
                      projectId={run.data!.project_id}
                      onRender={renderShort}
                    />
                  </div>
                ))}
              </div>
            </>
          )}

          {other.length > 0 && (
            <>
              <div className="section-gap">
                <h2>Other candidates ({other.length})</h2>
                {other.map((c) => (
                  <div key={c.id} style={{ marginBottom: 12 }}>
                    <CandidateCard
                      c={c}
                      projectId={run.data!.project_id}
                      onRender={renderShort}
                    />
                  </div>
                ))}
              </div>
            </>
          )}

          {candidates.data.length === 0 && !candidates.loading && (
            <EmptyState
              title="No candidates found"
              hint="The run may still be processing — check back shortly."
            />
          )}
        </>
      )}

      {candidates.loading && candidates.data === null && (
        <Loading label="Loading candidates…" />
      )}
      {candidates.error && (
        <ErrorState error={candidates.error} onRetry={candidates.refresh} />
      )}
    </>
  );
}
