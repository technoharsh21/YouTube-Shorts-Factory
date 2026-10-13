'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';

import { Badge, Card, Chip, ErrorState, Loading, PageHeader, ProgressBar, ProgressDots, Stat } from '@/components/ui';
import { api, fmtAgo, fmtDuration } from '@/lib/api';

/* ── shapes mirrored from batch_routes.py + schemas.py ────────────────── */

type BatchProgress = {
  requested: number;
  selected: number;
  narrating: number;
  tts: number;
  rendering: number;
  completed: number;
  failed: number;
  cancelled: number;
  pending: number;
};

type Batch = {
  id: string;
  project_id: string;
  source_id: string;
  run_id: string;
  requested_count: number;
  requirements: Record<string, unknown>;
  requirements_fingerprint: string;
  status: string;
  error: string | null;
  progress: BatchProgress;
  provenance: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
};

type BatchItem = {
  id: string;
  candidate_id: string;
  short_id: string | null;
  status: string;
  error: string | null;
  base_score: number | null;
  diversity_bonus: number;
  overlap_penalty: number;
  scene_penalty: number;
  selection_score: number;
  selection_reason: string;
  rejection_reason: string;
  start_s: number;
  end_s: number;
  duration_s: number;
  scene_ids: string[];
};

/** Item statuses that are still in progress (BATCH_ITEM_STATUSES minus terminal). */
const NON_TERMINAL_ITEM = new Set([
  'pending', 'selecting', 'narrating', 'timing', 'tts',
  'composing', 'rendering', 'validating',
]);

const TERMINAL_BATCH = new Set(['completed', 'failed', 'cancelled', 'partial']);

const ellipsis = (s: string, max = 260) => (
  <span
    style={{
      maxWidth: max,
      display: 'inline-block',
      overflow: 'hidden',
      textOverflow: 'ellipsis',
      whiteSpace: 'nowrap',
      verticalAlign: 'bottom',
    }}
    title={s}
  >
    {s}
  </span>
);

function categoryBadge(reason?: string) {
  if (!reason) return null;
  if (reason.includes('hindi_moment')) {
    return <span className="chip" style={{ background: 'rgba(239, 68, 68, 0.15)', color: '#f87171', border: '1px solid rgba(239, 68, 68, 0.3)', fontSize: 10, padding: '1px 6px', fontWeight: 600 }}>🇮🇳 Hindi Moment</span>;
  }
  if (reason.includes('english_moment')) {
    return <span className="chip" style={{ background: 'rgba(59, 130, 246, 0.15)', color: '#60a5fa', border: '1px solid rgba(59, 130, 246, 0.3)', fontSize: 10, padding: '1px 6px', fontWeight: 600 }}>🇬🇧 English Moment</span>;
  }
  if (reason.includes('hindi_recap')) {
    return <span className="chip" style={{ background: 'rgba(234, 88, 12, 0.15)', color: '#fb923c', border: '1px solid rgba(234, 88, 12, 0.3)', fontSize: 10, padding: '1px 6px', fontWeight: 600 }}>🇮🇳 Hindi Recap</span>;
  }
  if (reason.includes('english_recap')) {
    return <span className="chip" style={{ background: 'rgba(147, 51, 234, 0.15)', color: '#c084fc', border: '1px solid rgba(147, 51, 234, 0.3)', fontSize: 10, padding: '1px 6px', fontWeight: 600 }}>🇬🇧 English Recap</span>;
  }
  if (reason.includes('popular_dialogue')) {
    return <span className="chip" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#34d399', border: '1px solid rgba(16, 185, 129, 0.3)', fontSize: 10, padding: '1px 6px', fontWeight: 600 }}>💬 Dialogue</span>;
  }
  if (reason.includes('promo_teaser')) {
    return <span className="chip" style={{ background: 'rgba(236, 72, 153, 0.15)', color: '#f472b6', border: '1px solid rgba(236, 72, 153, 0.3)', fontSize: 10, padding: '1px 6px', fontWeight: 600 }}>🎬 Teaser</span>;
  }
  return null;
}

export default function BatchDetailClient({ batchId }: { batchId: string }) {
  const [batch, setBatch] = useState<Batch | null>(null);
  const [items, setItems] = useState<BatchItem[]>([]);
  const [error, setError] = useState<{ message: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [b, its] = await Promise.all([
        api<Batch>(`/batches/${encodeURIComponent(batchId)}`),
        api<BatchItem[]>(`/batches/${encodeURIComponent(batchId)}/items`),
      ]);
      setBatch(b);
      setItems(its);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? { message: e.message } : { message: String(e) });
    } finally {
      setLoading(false);
    }
  }, [batchId]);

  // Poll every 3s while the batch is active or any item is non-terminal.
  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!batch && !loading) return;
    const live =
      (batch != null && !TERMINAL_BATCH.has(batch.status)) ||
      items.some((i) => NON_TERMINAL_ITEM.has(i.status));
    if (!live) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = () => {
      if (document.visibilityState === 'visible') void refresh();
      timer = setTimeout(tick, 3000);
    };
    timer = setTimeout(tick, 3000);
    return () => {
      if (timer) clearTimeout(timer);
    };
  }, [batch, items, loading, refresh]);

  async function runAction(path: string) {
    setActionError(null);
    setActionBusy(true);
    try {
      await api(path, { method: 'POST' });
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setActionBusy(false);
    }
  }

  // Per-item retry: only the ONE failed short is reset and re-queued;
  // completed shorts and their artifacts are untouched.
  const [retryingItem, setRetryingItem] = useState<string | null>(null);

  async function retryItem(itemId: string) {
    setActionError(null);
    setRetryingItem(itemId);
    try {
      await api(
        `/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(itemId)}/retry`,
        { method: 'POST' },
      );
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setRetryingItem(null);
    }
  }

  const processing = batch
    ? batch.progress.narrating + batch.progress.tts + batch.progress.rendering
    : 0;
  const canCancel = batch != null && !TERMINAL_BATCH.has(batch.status);
  const canRetry = items.some((i) => i.status === 'failed');
  const done = batch
    ? batch.progress.completed + batch.progress.failed + batch.progress.cancelled
    : 0;
  const fraction =
    batch && batch.progress.requested > 0
      ? done / batch.progress.requested
      : 0;

  return (
    <>
      <PageHeader
        title="Batch detail"
        subtitle={
          batch
            ? `${batch.requested_count} Shorts requested · created ${fmtAgo(batch.created_at)}`
            : `Loading batch ${batchId.slice(0, 8)}…`
        }
        actions={
          <>
            {batch && (
              <Link className="btn secondary" href={`/candidates/${batch.run_id}`}>
                Candidate run
              </Link>
            )}
            <button className="secondary" disabled={loading} onClick={() => void refresh()}>
              Refresh
            </button>
          </>
        }
      />

      {error && <ErrorState error={error} onRetry={() => void refresh()} />}
      {actionError && <ErrorState error={{ message: actionError }} />}
      {loading && !batch && <Loading label="Loading batch…" />}

      {batch && (
        <>
          <div className="grid stats">
            <Stat value={batch.progress.requested} label="Requested" />
            <Stat value={batch.progress.selected} label="Selected" />
            <Stat value={batch.progress.pending} label="Pending" />
            <Stat
              value={processing}
              label="Processing"
              tone={processing > 0 ? 'warn' : undefined}
            />
            <Stat
              value={batch.progress.completed}
              label="Completed"
              tone={batch.progress.completed > 0 ? 'ok' : undefined}
            />
            <Stat
              value={batch.progress.failed}
              label="Failed"
              tone={batch.progress.failed > 0 ? 'err' : undefined}
            />
            <Stat value={batch.progress.cancelled} label="Cancelled" />
          </div>

          <div className="section-gap" />
          <Card
            title="Progress & actions"
            actions={
              <>
                {canCancel ? (
                  <button
                    className="danger"
                    disabled={actionBusy}
                    onClick={() => void runAction(`/batches/${encodeURIComponent(batchId)}/cancel`)}
                    title="Cancel the batch — stops new short creation; already-running shorts continue"
                  >
                    {actionBusy ? 'Working…' : 'Cancel batch'}
                  </button>
                ) : (
                  <button
                    className="danger"
                    disabled
                    title={`Batch is ${batch.status} — nothing left to cancel`}
                  >
                    Cancel batch
                  </button>
                )}
                {canRetry ? (
                  <button
                    disabled={actionBusy}
                    onClick={() => void runAction(`/batches/${encodeURIComponent(batchId)}/retry-failed`)}
                    title="Retry failed shorts only — successful shorts are not re-run"
                  >
                    {actionBusy ? 'Working…' : 'Retry failed'}
                  </button>
                ) : (
                  <button disabled title="No failed items to retry">
                    Retry failed
                  </button>
                )}
                {done > 0 && (
                  <Link
                    href="/autopilot"
                    className="btn sm"
                    style={{
                      background: 'linear-gradient(135deg, var(--accent) 0%, #3b82f6 100%)',
                      color: '#fff',
                      fontWeight: 700,
                    }}
                  >
                    🚀 Review in Autopilot →
                  </Link>
                )}
              </>
            }
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, gap: 10, flexWrap: 'wrap' }}>
              <div className="flex items-center gap-2">
                <Badge status={batch.status} />
                <ProgressDots done={done} total={batch.progress.requested} />
              </div>
              <span className="muted" style={{ fontSize: 12 }}>
                updated {fmtAgo(batch.updated_at)}
              </span>
            </div>
            <ProgressBar fraction={fraction} />
            <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
              {batch.progress.narrating > 0 && <Chip>✎ {batch.progress.narrating} narrating</Chip>}
              {batch.progress.tts > 0 && <Chip>♪ {batch.progress.tts} voicing</Chip>}
              {batch.progress.rendering > 0 && <Chip>⛭ {batch.progress.rendering} rendering</Chip>}
              {batch.progress.pending > 0 && <Chip>{batch.progress.pending} queued</Chip>}
              {batch.error && <span style={{ color: 'var(--err)', fontSize: 12 }}>{ellipsis(batch.error, 480)}</span>}
            </div>
          </Card>

          <div className="section-gap">
            <h2>Items ({items.length})</h2>
            {items.length === 0 && !loading ? (
              <div className="empty">
                <div className="title">No items yet</div>
                <div>Candidate selection is still running — the list fills in as the batch selects.</div>
              </div>
            ) : items.length > 0 ? (
              <div className="card">
                <table>
                  <thead>
                    <tr>
                      <th>Short</th>
                      <th>Candidate</th>
                      <th>Status</th>
                      <th>Range</th>
                      <th>Selection score</th>
                      <th>Diversity / penalties</th>
                      <th>Reason</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((item, idx) => (
                      <tr key={item.id}>
                        <td>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <span style={{ fontWeight: 600 }}>
                              Short {String(idx + 1).padStart(2, '0')}
                            </span>
                            {categoryBadge(item.selection_reason)}
                          </div>
                          {item.short_id ? (
                            <Link href={`/shorts/${item.short_id}`} title={item.short_id} style={{ fontSize: 12 }}>
                              Open Short →
                            </Link>
                          ) : (
                            <div className="muted" style={{ fontSize: 12 }}>not created yet</div>
                          )}
                          {item.error && (
                            <div style={{ fontSize: 12, color: 'var(--err)' }} title={item.error}>
                              {ellipsis(item.error, 200)}
                            </div>
                          )}
                        </td>
                        <td>
                          <Link href={`/candidates/${batch.run_id}`} className="mono" title={item.candidate_id} style={{ fontSize: 11 }}>
                            moment {item.candidate_id.slice(0, 8)}…
                          </Link>
                        </td>
                        <td><Badge status={item.status} /></td>
                        <td className="mono">
                          {fmtDuration(item.start_s)} – {fmtDuration(item.end_s)}
                          <span className="muted"> ({fmtDuration(item.duration_s)})</span>
                        </td>
                        <td>
                          {item.selection_score ? item.selection_score.toFixed(3) : '—'}
                          {item.base_score != null && (
                            <span className="muted" title="base score"> ({item.base_score.toFixed(3)})</span>
                          )}
                        </td>
                        <td style={{ fontSize: 12 }}>
                          {item.diversity_bonus > 0 && (
                            <span style={{ color: 'var(--ok)' }} title="diversity bonus">+{item.diversity_bonus.toFixed(3)} </span>
                          )}
                          {item.overlap_penalty > 0 && (
                            <span style={{ color: 'var(--err)' }} title="overlap penalty">−{item.overlap_penalty.toFixed(3)} </span>
                          )}
                          {item.scene_penalty > 0 && (
                            <span style={{ color: 'var(--warn)' }} title="scene reuse penalty">−{item.scene_penalty.toFixed(3)} </span>
                          )}
                          {item.scene_ids.length > 0 && (
                            <span className="muted" title={`scenes: ${item.scene_ids.join(', ')}`}>
                              · {item.scene_ids.length} scene{item.scene_ids.length > 1 ? 's' : ''}
                            </span>
                          )}
                          {!item.diversity_bonus && !item.overlap_penalty && !item.scene_penalty && item.scene_ids.length === 0 && (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          {item.rejection_reason ? (
                            <span style={{ color: 'var(--err)' }} title={item.rejection_reason}>
                              Rejected: {ellipsis(item.rejection_reason, 220)}
                            </span>
                          ) : item.selection_reason ? (
                            ellipsis(item.selection_reason, 220)
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          {item.status === 'failed' && (
                            <button
                              className="sm secondary"
                              disabled={retryingItem === item.id}
                              onClick={() => void retryItem(item.id)}
                              title="Retry this one failed short only — completed shorts are untouched"
                            >
                              {retryingItem === item.id ? 'Retrying…' : 'Retry'}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </div>
        </>
      )}
    </>
  );
}
