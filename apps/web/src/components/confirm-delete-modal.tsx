'use client';

import { useEffect, useRef, useState } from 'react';
import { ErrorState } from '@/components/ui';

export type DeletableProject = {
  id: string;
  name: string;
  source_count?: number;
  short_total?: number;
  short_completed?: number;
  yt_scheduled?: number;
  yt_published?: number;
};

/**
 * Native <dialog>: focus-trapped, Esc closes, backdrop click closes.
 * Handles safe deletion and force-delete confirmation when published shorts exist.
 */
export function ConfirmProjectDelete({
  project,
  error,
  busy,
  onCancel,
  onConfirm,
}: {
  project: DeletableProject | null;
  error: string | null;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (force: boolean) => void;
}) {
  const ref = useRef<HTMLDialogElement | null>(null);
  const [force, setForce] = useState(false);

  useEffect(() => {
    setForce(false);
  }, [project]);

  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    if (project && !dlg.open) dlg.showModal();
    if (!project && dlg.open) dlg.close();
  }, [project]);

  const publishedCount = project?.yt_published ?? 0;
  const hasPublished = publishedCount > 0 || (error ? error.includes('force=true') || error.includes('published YouTube') : false);

  return (
    <dialog
      ref={ref}
      className="confirm-dialog"
      onClose={onCancel}
      onClick={(e) => {
        // Backdrop click closes (unless a delete is in flight).
        if (e.target === ref.current && !busy) onCancel();
      }}
    >
      {project ? (
        <>
          <h3>Delete project “{project.name}”?</h3>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            This permanently removes:
          </p>
          <ul>
            {project.source_count !== undefined ? (
              <li>
                {project.source_count} source video
                {project.source_count === 1 ? '' : 's'} and their stored copies
              </li>
            ) : (
              <li>All source videos and their stored copies</li>
            )}
            {project.short_total !== undefined ? (
              <li>
                {project.short_total} generated short
                {project.short_total === 1 ? '' : 's'}
                {(project.short_completed ?? 0) > 0
                  ? ` (${project.short_completed} completed)`
                  : ''}
              </li>
            ) : (
              <li>All generated shorts and rendered videos</li>
            )}
            {(project.yt_scheduled ?? 0) > 0 ? (
              <li>{project.yt_scheduled} scheduled YouTube publish(es)</li>
            ) : null}
            {publishedCount > 0 ? (
              <li>
                the publishing history of {publishedCount} published
                upload(s)
              </li>
            ) : null}
            <li>All jobs, reviews and analytics for this project</li>
          </ul>

          {hasPublished ? (
            <div
              style={{
                background: 'rgba(234, 179, 8, 0.08)',
                border: '1px solid rgba(234, 179, 8, 0.3)',
                borderRadius: 6,
                padding: '10px 12px',
                marginTop: 12,
                marginBottom: 12,
              }}
            >
              <p
                style={{
                  margin: 0,
                  fontSize: 13,
                  color: '#eab308',
                  fontWeight: 600,
                }}
              >
                ⚠️ Warning: This project contains {publishedCount > 0 ? publishedCount : ''} published YouTube upload(s).
              </p>
              <p className="muted" style={{ margin: '4px 0 0', fontSize: 12 }}>
                Deleting will erase all local database records, channel schedule links, and history for these published videos. (Live videos on YouTube are not deleted).
              </p>
              <label
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  marginTop: 10,
                  fontSize: 13,
                  cursor: 'pointer',
                }}
              >
                <input
                  type="checkbox"
                  checked={force}
                  onChange={(e) => setForce(e.target.checked)}
                />
                <span>I understand and want to permanently delete this project</span>
              </label>
            </div>
          ) : (
            <p className="muted" style={{ margin: 0, fontSize: 12 }}>
              This cannot be undone. Other projects are never affected.
            </p>
          )}

          {error ? <ErrorState error={{ message: error }} /> : null}
          <div className="btn-row" style={{ marginTop: 16 }}>
            <button type="button" className="secondary" onClick={onCancel} disabled={busy}>
              Keep project
            </button>
            <button
              type="button"
              className="danger"
              onClick={() => onConfirm(force)}
              disabled={busy || (hasPublished && !force)}
            >
              {busy ? 'Deleting…' : force ? 'Force delete permanently' : 'Delete permanently'}
            </button>
          </div>
        </>
      ) : null}
    </dialog>
  );
}
