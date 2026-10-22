'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { Badge, Card, EmptyState, PageHeader, Stat } from '@/components/ui';
import { API_URL, api } from '@/lib/api';

/* ── Shapes ─────────────────────────────────────────────────────────────── */

type OverviewData = {
  pending_review_count: number;
  scheduled_count: number;
  paused_count?: number;
  is_all_paused?: boolean;
  uploaded_count: number;
  daily_target: number;
  time_slots: string[];
  timezone: string;
  youtube_connected: boolean;
  channel_title?: string | null;
};

type ReviewItem = {
  id: string;
  project_id: string;
  project_name: string;
  source_id: string;
  source_filename: string;
  title: string;
  description: string;
  tags: string[];
  pinned_comment: string;
  category_id?: string;
  category_name?: string;
  hook?: string;
  payoff?: string;
  short_type: string;
  language: string;
  output_path: string;
  video_url: string;
  thumbnail_url: string;
  review_status: string;
  created_at: string;
};

type ScheduledItem = {
  schedule_id: string;
  short_id: string;
  project_id: string;
  project_name: string;
  source_filename: string;
  title: string;
  short_type: string;
  language: string;
  scheduled_at_utc: string;
  schedule_state?: string;
  upload_status: string;
  video_url: string;
  thumbnail_url: string;
  created_at: string;
};

type UploadedItem = {
  upload_id: string;
  short_id: string;
  youtube_video_id: string;
  youtube_url: string;
  title: string;
  project_id: string;
  project_name: string;
  source_filename: string;
  short_type: string;
  language: string;
  uploaded_at: string;
  video_url: string;
  thumbnail_url: string;
  can_delete: boolean;
};

type PublishingConfig = {
  daily_target: number;
  time_slots: string[];
  timezone: string;
};

type EditMetadataForm = {
  shortId: string;
  title: string;
  description: string;
  tags: string;
  pinnedComment: string;
  privacyStatus: string;
};

export default function AutopilotClient() {
  const [activeTab, setActiveTab] = useState<'review' | 'schedule' | 'uploaded'>('review');

  // Main datasets
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [reviewItems, setReviewItems] = useState<ReviewItem[]>([]);
  const [scheduledItems, setScheduledItems] = useState<ScheduledItem[]>([]);
  const [uploadedItems, setUploadedItems] = useState<UploadedItem[]>([]);

  // Loading states
  const [loading, setLoading] = useState<boolean>(true);
  const [actionLoadingId, setActionLoadingId] = useState<string | null>(null);
  const [bannerNotice, setBannerNotice] = useState<{ type: 'ok' | 'err'; message: string } | null>(null);

  // Modals
  const [editingItem, setEditingItem] = useState<EditMetadataForm | null>(null);
  const [rejectingItem, setRejectingItem] = useState<{ shortId: string; title: string; reason: string } | null>(null);
  const [deletingItem, setDeletingItem] = useState<UploadedItem | null>(null);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const [configForm, setConfigForm] = useState<PublishingConfig>({
    daily_target: 3,
    time_slots: ['09:30', '14:30', '19:30'],
    timezone: 'Asia/Kolkata',
  });

  /* ── Data Fetching ──────────────────────────────────────────────────────── */

  const loadData = useCallback(async () => {
    try {
      const [ov, rev, sch, upl] = await Promise.all([
        api<OverviewData>('/autopilot/overview'),
        api<ReviewItem[]>('/autopilot/review-queue'),
        api<ScheduledItem[]>('/autopilot/schedule-queue'),
        api<UploadedItem[]>('/autopilot/uploaded'),
      ]);
      setOverview(ov);
      setReviewItems(rev);
      setScheduledItems(sch);
      setUploadedItems(upl);
      if (ov) {
        setConfigForm({
          daily_target: ov.daily_target || 3,
          time_slots: ov.time_slots || ['09:30', '14:30', '19:30'],
          timezone: ov.timezone || 'Asia/Kolkata',
        });
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to load autopilot data';
      setBannerNotice({ type: 'err', message });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Automatically clear banner after 7 seconds
  useEffect(() => {
    if (bannerNotice) {
      const timer = setTimeout(() => setBannerNotice(null), 7000);
      return () => clearTimeout(timer);
    }
  }, [bannerNotice]);

  /* ── Actions ────────────────────────────────────────────────────────────── */

  // 1-Click Approve and Queue into Daily Schedule
  const handleApprove = async (item: ReviewItem, customMeta?: EditMetadataForm) => {
    setActionLoadingId(item.id);
    try {
      const payload: {
        title?: string;
        description?: string;
        tags?: string[];
        pinned_comment?: string;
        privacy_status?: string;
      } = {};

      if (customMeta) {
        payload.title = customMeta.title;
        payload.description = customMeta.description;
        payload.tags = customMeta.tags
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean);
        payload.pinned_comment = customMeta.pinnedComment;
        payload.privacy_status = customMeta.privacyStatus;
      }

      const res = await api<{
        ok: boolean;
        scheduled_slot?: { date_str: string; time_str: string; timezone: string };
      }>(`/autopilot/review-queue/${item.id}/approve`, {
        method: 'POST',
        json: payload,
      });

      const slotMsg = res.scheduled_slot
        ? ` (Scheduled for ${res.scheduled_slot.date_str} at ${res.scheduled_slot.time_str} ${res.scheduled_slot.timezone})`
        : '';
      setBannerNotice({
        type: 'ok',
        message: `✓ Approved "${customMeta?.title || item.title}"! Added to daily release queue${slotMsg}.`,
      });

      setEditingItem(null);
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Approval failed';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Reject Short
  const handleReject = async () => {
    if (!rejectingItem) return;
    setActionLoadingId(rejectingItem.shortId);
    try {
      await api(`/autopilot/review-queue/${rejectingItem.shortId}/reject`, {
        method: 'POST',
        json: { reason: rejectingItem.reason || 'Rejected by creator' },
      });
      setBannerNotice({
        type: 'ok',
        message: `Rejected short "${rejectingItem.title}".`,
      });
      setRejectingItem(null);
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Rejection failed';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Immediate YouTube Upload for Scheduled Short
  const handlePublishNow = async (item: ScheduledItem) => {
    setActionLoadingId(item.short_id);
    try {
      await api(`/autopilot/schedule-queue/${item.short_id}/publish-now`, {
        method: 'POST',
      });
      setBannerNotice({
        type: 'ok',
        message: `⚡ Upload initiated for "${item.title}"! Publishing to YouTube channel…`,
      });
      await loadData();
      setActiveTab('uploaded');
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Immediate publish failed';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Pause Scheduled Upload
  const handlePauseSchedule = async (item: ScheduledItem) => {
    setActionLoadingId(item.schedule_id || item.short_id);
    try {
      await api(`/youtube/schedules/${item.schedule_id}/pause`, { method: 'POST' });
      setBannerNotice({
        type: 'ok',
        message: `⏸️ Upload paused for "${item.title}". It will not be uploaded until resumed.`,
      });
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Pause failed';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Resume Scheduled Upload
  const handleResumeSchedule = async (item: ScheduledItem) => {
    setActionLoadingId(item.schedule_id || item.short_id);
    try {
      await api(`/youtube/schedules/${item.schedule_id}/resume`, { method: 'POST' });
      setBannerNotice({
        type: 'ok',
        message: `▶️ Upload resumed for "${item.title}". It will upload when due.`,
      });
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Resume failed';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Pause All Scheduled Uploads
  const handlePauseAll = async () => {
    setActionLoadingId('all-schedules');
    try {
      const res = await api<{ ok: boolean; paused_count: number }>('/autopilot/schedule-queue/pause-all', {
        method: 'POST',
      });
      setBannerNotice({
        type: 'ok',
        message: `⏸️ Paused all ${res.paused_count} scheduled uploads! Automatic YouTube publishing is completely stopped.`,
      });
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to pause all uploads';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Resume All Scheduled Uploads
  const handleResumeAll = async () => {
    setActionLoadingId('all-schedules');
    try {
      const res = await api<{ ok: boolean; resumed_count: number }>('/autopilot/schedule-queue/resume-all', {
        method: 'POST',
      });
      setBannerNotice({
        type: 'ok',
        message: `▶️ Resumed all ${res.resumed_count} scheduled uploads! They will publish to YouTube when their slots arrive.`,
      });
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to resume all uploads';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Delete Short from Disk & Database
  const handleDeleteShort = async () => {
    if (!deletingItem) return;
    setActionLoadingId(deletingItem.short_id);
    try {
      await api(`/autopilot/shorts/${deletingItem.short_id}`, {
        method: 'DELETE',
      });
      setBannerNotice({
        type: 'ok',
        message: `🗑️ Deleted local short "${deletingItem.title}". Disk space reclaimed.`,
      });
      setDeletingItem(null);
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Deletion failed';
      setBannerNotice({ type: 'err', message });
    } finally {
      setActionLoadingId(null);
    }
  };

  // Update Cadence Configuration
  const handleSaveConfig = async () => {
    try {
      await api('/autopilot/config', {
        method: 'PUT',
        json: {
          daily_target: Number(configForm.daily_target) || 3,
          time_slots: configForm.time_slots,
          timezone: configForm.timezone.trim() || 'Asia/Kolkata',
        },
      });
      setBannerNotice({
        type: 'ok',
        message: '✓ Publishing cadence settings saved successfully!',
      });
      setSettingsOpen(false);
      await loadData();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to update settings';
      setBannerNotice({ type: 'err', message });
    }
  };

  /* ── Format Helpers ─────────────────────────────────────────────────────── */

  const formatScheduleDate = (utcIso: string) => {
    try {
      const d = new Date(utcIso);
      return d.toLocaleString(undefined, {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return utcIso;
    }
  };

  /* ── Render ─────────────────────────────────────────────────────────────── */

  const totalScheduled = scheduledItems.length;
  const pausedCount = scheduledItems.filter((s) => s.schedule_state === 'paused').length;
  const isAllPaused = totalScheduled > 0 && pausedCount === totalScheduled;
  const hasActiveSchedules = totalScheduled > 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-6)' }}>
      {/* Page Header */}
      <PageHeader
        title="⚡ Autopilot Release Hub"
        subtitle="Cross-project review pipeline: Review all rendered videos, approve into the daily 3-per-day YouTube publishing schedule, and clean up uploaded media."
        actions={
          <div className="btn-row">
            {hasActiveSchedules && (
              isAllPaused ? (
                <button
                  type="button"
                  style={{
                    background: '#10b981',
                    color: '#fff',
                    fontWeight: 700,
                  }}
                  onClick={handleResumeAll}
                  disabled={actionLoadingId === 'all-schedules'}
                  title="Resume all paused scheduled uploads"
                >
                  {actionLoadingId === 'all-schedules' ? 'Resuming…' : `▶️ Resume All (${pausedCount})`}
                </button>
              ) : (
                <button
                  type="button"
                  className="secondary"
                  style={{
                    borderColor: '#f59e0b',
                    color: '#f59e0b',
                    fontWeight: 700,
                  }}
                  onClick={handlePauseAll}
                  disabled={actionLoadingId === 'all-schedules'}
                  title="Pause all scheduled uploads so no shorts are uploaded"
                >
                  {actionLoadingId === 'all-schedules' ? 'Pausing…' : `⏸️ Pause All Uploads (${totalScheduled})`}
                </button>
              )
            )}
            <button
              type="button"
              className="secondary"
              onClick={() => setSettingsOpen(true)}
              title="Configure daily upload cadence & slots"
            >
              ⚙ Publishing Cadence (3/day)
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setLoading(true);
                loadData();
              }}
              disabled={loading}
            >
              ↻ Refresh
            </button>
          </div>
        }
      />

      {/* Global Alert / Notice */}
      {bannerNotice && (
        <div
          style={{
            padding: '12px 18px',
            borderRadius: 'var(--radius-sm)',
            background: bannerNotice.type === 'ok' ? 'var(--ok-dim)' : 'var(--err-dim)',
            border: `1px solid ${bannerNotice.type === 'ok' ? 'var(--ok-border)' : 'var(--err-border)'}`,
            color: bannerNotice.type === 'ok' ? 'var(--ok)' : 'var(--err)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            fontSize: 14,
            fontWeight: 500,
          }}
        >
          <span>{bannerNotice.message}</span>
          <button
            type="button"
            className="ghost sm"
            onClick={() => setBannerNotice(null)}
            style={{ color: 'inherit' }}
          >
            ✕
          </button>
        </div>
      )}

      {/* Stat Bar */}
      <div className="grid-stats">
        <Stat
          value={overview?.pending_review_count ?? 0}
          label="Needs Review"
          tone={(overview?.pending_review_count ?? 0) > 0 ? 'warn' : 'ok'}
        />
        <Stat
          value={overview?.scheduled_count ?? 0}
          label="Publishing Schedule"
        />
        <Stat
          value={overview?.uploaded_count ?? 0}
          label="Uploaded to YouTube"
          tone="ok"
        />
        <Stat
          value={`${overview?.daily_target ?? 3} / day`}
          label={`Cadence (${overview?.timezone?.split('/')[1] || overview?.timezone || 'IST'})`}
        />
        <Stat
          value={
            overview?.youtube_connected ? (
              <span style={{ color: 'var(--ok)', fontSize: 13, fontWeight: 600 }}>
                ● {overview.channel_title || 'Connected'}
              </span>
            ) : (
              <span style={{ color: 'var(--warn)', fontSize: 13, fontWeight: 600 }}>
                ⚠ Not Connected
              </span>
            )
          }
          label="YouTube Channel"
        />
      </div>

      {/* Navigation Tabs */}
      <div className="tabs" style={{ borderBottom: '1px solid var(--border)' }}>
        <button
          type="button"
          className={`tab-btn ${activeTab === 'review' ? 'active' : ''}`}
          onClick={() => setActiveTab('review')}
        >
          📋 Needs Review
          <span
            className={`chip ${
              (overview?.pending_review_count ?? 0) > 0 ? 'score-mid' : ''
            }`}
            style={{ marginLeft: 6 }}
          >
            {overview?.pending_review_count ?? reviewItems.length}
          </span>
        </button>

        <button
          type="button"
          className={`tab-btn ${activeTab === 'schedule' ? 'active' : ''}`}
          onClick={() => setActiveTab('schedule')}
        >
          📅 Publishing Schedule (3/day)
          <span className="chip" style={{ marginLeft: 6 }}>
            {overview?.scheduled_count ?? scheduledItems.length}
          </span>
          {isAllPaused && (
            <span
              className="chip"
              style={{
                marginLeft: 6,
                background: 'rgba(234, 179, 8, 0.2)',
                color: '#eab308',
                borderColor: 'rgba(234, 179, 8, 0.4)',
                fontWeight: 700,
              }}
            >
              PAUSED
            </span>
          )}
        </button>

        <button
          type="button"
          className={`tab-btn ${activeTab === 'uploaded' ? 'active' : ''}`}
          onClick={() => setActiveTab('uploaded')}
        >
          ✅ Uploaded to YouTube
          <span className="chip score-good" style={{ marginLeft: 6 }}>
            {overview?.uploaded_count ?? uploadedItems.length}
          </span>
        </button>
      </div>

      {/* ─────────────────────────────────────────────────────────────────────
          TAB 1: NEEDS REVIEW
         ───────────────────────────────────────────────────────────────────── */}
      {activeTab === 'review' && (
        <div>
          {reviewItems.length === 0 ? (
            <EmptyState
              title="All rendered shorts have been reviewed!"
              hint="Render new shorts inside any project or batch. Completed videos will show up here automatically for approval and 3-per-day release scheduling."
              action={
                <Link href="/projects" className="btn secondary">
                  Go to Projects
                </Link>
              }
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-4)' }}>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  padding: '10px 16px',
                  background: 'var(--panel-2)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 13,
                  color: 'var(--text-2)',
                }}
              >
                <span>
                  Showing <strong>{reviewItems.length}</strong> rendered shorts across all projects pending review. Approving will automatically assign them to the daily 3-per-day YouTube queue.
                </span>
                <span className="chip">Target: 3 Uploads / Day</span>
              </div>

              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fill, minmax(420px, 1fr))',
                  gap: 'var(--sp-4)',
                }}
              >
                {reviewItems.map((item) => (
                  <Card key={item.id}>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                      {/* Video Preview */}
                      <div
                        style={{
                          position: 'relative',
                          width: '100%',
                          backgroundColor: '#0a0a0c',
                          borderRadius: 'var(--radius-sm)',
                          overflow: 'hidden',
                          display: 'flex',
                          justifyContent: 'center',
                          alignItems: 'center',
                          maxHeight: '380px',
                        }}
                      >
                        <video
                          key={item.id}
                          controls
                          preload="metadata"
                          poster={`${API_URL}${item.thumbnail_url}`}
                          src={`${API_URL}${item.video_url}`}
                          style={{
                            maxHeight: '380px',
                            maxWidth: '100%',
                            objectFit: 'contain',
                          }}
                        />
                      </div>

                      {/* Title & Metadata Badges */}
                      <div>
                        <div
                          style={{
                            display: 'flex',
                            gap: 6,
                            flexWrap: 'wrap',
                            marginBottom: 8,
                          }}
                        >
                          <span className="chip" title="Project">
                            📁 {item.project_name}
                          </span>
                          <span className="chip" title="Source episode">
                            🎬 {item.source_filename}
                          </span>
                          <Badge status={item.short_type} label={item.short_type} />
                          <span className="chip" style={{ textTransform: 'uppercase' }}>
                            {item.language === 'hi' ? '🇮🇳 HI' : '🇬🇧 EN'}
                          </span>
                          <span
                            className="chip"
                            style={{
                              background: '#f59e0b18',
                              color: '#d97706',
                              borderColor: '#f59e0b40',
                              fontWeight: 600,
                            }}
                            title="YouTube Category: Entertainment (ID 24)"
                          >
                            🎭 Entertainment (24)
                          </span>
                          <Badge status="NEEDS_REVIEW" label="Needs Review" />
                        </div>

                        <h3
                          style={{
                            margin: '0 0 6px',
                            fontSize: 16,
                            fontWeight: 700,
                            lineHeight: 1.3,
                            color: 'var(--text)',
                          }}
                        >
                          {item.title}
                        </h3>

                        {item.hook && (
                          <p
                            style={{
                              margin: '0 0 6px',
                              fontSize: 13,
                              color: 'var(--text-2)',
                              fontStyle: 'italic',
                              background: 'var(--panel-2)',
                              padding: '6px 10px',
                              borderRadius: 6,
                            }}
                          >
                            <strong>Hook:</strong> &ldquo;{item.hook}&rdquo;
                          </p>
                        )}

                        {item.description && (
                          <p
                            style={{
                              margin: '0 0 6px',
                              fontSize: 12,
                              color: 'var(--text-2)',
                              lineHeight: 1.4,
                              maxHeight: 48,
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              display: '-webkit-box',
                              WebkitLineClamp: 2,
                              WebkitBoxOrient: 'vertical',
                            }}
                          >
                            <strong>Desc:</strong> {item.description}
                          </p>
                        )}

                        {item.tags && item.tags.length > 0 && (
                          <div
                            style={{
                              display: 'flex',
                              gap: 4,
                              flexWrap: 'wrap',
                              margin: '4px 0 6px',
                            }}
                          >
                            {item.tags.slice(0, 5).map((t) => (
                              <span
                                key={t}
                                style={{
                                  fontSize: 11,
                                  padding: '1px 6px',
                                  borderRadius: 4,
                                  background: 'var(--panel-2)',
                                  color: 'var(--text-3)',
                                }}
                              >
                                #{t}
                              </span>
                            ))}
                            {item.tags.length > 5 && (
                              <span style={{ fontSize: 11, color: 'var(--text-3)', alignSelf: 'center' }}>
                                +{item.tags.length - 5} more
                              </span>
                            )}
                          </div>
                        )}

                        {item.pinned_comment && (
                          <div
                            style={{
                              fontSize: 12,
                              color: 'var(--text-3)',
                              whiteSpace: 'pre-line',
                              lineHeight: 1.4,
                              maxHeight: 60,
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              marginTop: 6,
                            }}
                          >
                            <strong>Pinned Comment:</strong> {item.pinned_comment}
                          </div>
                        )}
                      </div>

                      {/* Action Bar */}
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          paddingTop: 10,
                          borderTop: '1px solid var(--border-2)',
                          flexWrap: 'wrap',
                          gap: 8,
                        }}
                      >
                        <div className="btn-row">
                          <button
                            type="button"
                            className="secondary sm"
                            onClick={() =>
                              setEditingItem({
                                shortId: item.id,
                                title: item.title,
                                description: item.description || '',
                                tags: (item.tags || []).join(', '),
                                pinnedComment: item.pinned_comment || '',
                                privacyStatus: 'public',
                              })
                            }
                          >
                            ✎ Edit Metadata
                          </button>
                          <a
                            href={`${API_URL}/shorts/${item.id}/media/video?download=1`}
                            className="btn secondary sm"
                            download
                            title="Download rendered MP4 to your computer"
                          >
                            Download ⤓
                          </a>
                          <Link
                            href={`/shorts/${item.id}`}
                            className="btn secondary sm"
                            title="Inspect complete short details"
                          >
                            Details ↗
                          </Link>
                        </div>

                        <div className="btn-row">
                          <button
                            type="button"
                            className="danger sm"
                            onClick={() =>
                              setRejectingItem({
                                shortId: item.id,
                                title: item.title,
                                reason: 'Rejected by creator',
                              })
                            }
                            disabled={actionLoadingId === item.id}
                          >
                            ✕ Reject
                          </button>
                          <button
                            type="button"
                            className="sm"
                            style={{
                              background: 'linear-gradient(135deg, var(--ok) 0%, #15803d 100%)',
                              color: '#fff',
                              fontWeight: 700,
                            }}
                            onClick={() => handleApprove(item)}
                            disabled={actionLoadingId === item.id}
                          >
                            {actionLoadingId === item.id
                              ? 'Queueing…'
                              : '✓ Approve & Queue (Daily 3)'}
                          </button>
                        </div>
                      </div>
                    </div>
                  </Card>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ─────────────────────────────────────────────────────────────────────
          TAB 2: PUBLISHING SCHEDULE (3/DAY)
         ───────────────────────────────────────────────────────────────────── */}
      {activeTab === 'schedule' && (
        <div>
          <div
            style={{
              padding: '12px 18px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--panel-2)',
              border: '1px solid var(--border)',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginBottom: 'var(--sp-4)',
              flexWrap: 'wrap',
              gap: 8,
            }}
          >
            <div>
              <div style={{ fontWeight: 600, fontSize: 14 }}>
                Daily Cadence: 3 Shorts Per Day ({overview?.time_slots?.join(', ') || '09:30, 14:30, 19:30'})
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-2)', marginTop: 2 }}>
                Timezone: {overview?.timezone || 'Asia/Kolkata'}. Approved shorts are automatically dispatched to YouTube when their slot arrives.
              </div>
            </div>
            <div className="btn-row">
              {hasActiveSchedules && (
                isAllPaused ? (
                  <button
                    type="button"
                    className="sm"
                    style={{
                      background: '#10b981',
                      color: '#fff',
                      fontWeight: 700,
                    }}
                    onClick={handleResumeAll}
                    disabled={actionLoadingId === 'all-schedules'}
                    title="Resume all paused YouTube uploads"
                  >
                    {actionLoadingId === 'all-schedules' ? 'Resuming…' : `▶️ Resume All Uploads (${pausedCount})`}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="secondary sm"
                    style={{
                      borderColor: '#f59e0b',
                      color: '#f59e0b',
                      fontWeight: 700,
                    }}
                    onClick={handlePauseAll}
                    disabled={actionLoadingId === 'all-schedules'}
                    title="Pause all scheduled video uploads so no shorts are uploaded"
                  >
                    {actionLoadingId === 'all-schedules' ? 'Pausing…' : `⏸️ Pause All Uploads (${totalScheduled})`}
                  </button>
                )
              )}
              <button
                type="button"
                className="secondary sm"
                onClick={() => setSettingsOpen(true)}
              >
                ⚙ Edit Cadence Slots
              </button>
            </div>
          </div>

          {isAllPaused && (
            <div
              style={{
                padding: '14px 18px',
                borderRadius: 'var(--radius-sm)',
                background: 'rgba(234, 179, 8, 0.12)',
                border: '1px solid rgba(234, 179, 8, 0.35)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 'var(--sp-4)',
                gap: 12,
                flexWrap: 'wrap',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span style={{ fontSize: 24 }}>⏸️</span>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 14, color: '#eab308' }}>
                    Publishing Queue is PAUSED ({pausedCount} short{pausedCount > 1 ? 's' : ''} on hold)
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-2)' }}>
                    All automated YouTube uploads are stopped. Shorts will remain in their slots but will not be published until you resume.
                  </div>
                </div>
              </div>
              <button
                type="button"
                className="sm"
                style={{
                  background: '#10b981',
                  color: '#fff',
                  fontWeight: 700,
                }}
                onClick={handleResumeAll}
                disabled={actionLoadingId === 'all-schedules'}
              >
                {actionLoadingId === 'all-schedules' ? 'Resuming…' : '▶️ Resume All Now'}
              </button>
            </div>
          )}

          {scheduledItems.length === 0 ? (
            <EmptyState
              title="No shorts in publishing schedule."
              hint="Go to the 'Needs Review' tab to approve completed shorts. Approved shorts will be assigned to upcoming 3-per-day release slots automatically."
              action={
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setActiveTab('review')}
                >
                  Review Pending Shorts ({reviewItems.length})
                </button>
              }
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-3)' }}>
              {scheduledItems.map((item, index) => (
                <Card key={item.schedule_id || item.short_id}>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 16,
                      flexWrap: 'wrap',
                    }}
                  >
                    {/* Left: Video & Details */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 16, flex: 1, minWidth: 280 }}>
                      <div
                        style={{
                          width: 80,
                          height: 110,
                          backgroundColor: '#0a0a0c',
                          borderRadius: 'var(--radius-xs)',
                          overflow: 'hidden',
                          flexShrink: 0,
                          position: 'relative',
                        }}
                      >
                        <video
                          key={item.short_id}
                          preload="metadata"
                          poster={`${API_URL}${item.thumbnail_url}`}
                          src={`${API_URL}${item.video_url}`}
                          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        />
                        <div
                          style={{
                            position: 'absolute',
                            top: 4,
                            left: 4,
                            background: 'rgba(0,0,0,0.7)',
                            color: '#fff',
                            fontSize: 10,
                            padding: '1px 5px',
                            borderRadius: 4,
                            fontWeight: 700,
                          }}
                        >
                          #{index + 1}
                        </div>
                      </div>

                      <div style={{ flex: 1 }}>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 4 }}>
                          {item.schedule_state === 'paused' ? (
                            <span
                              className="chip"
                              style={{
                                background: 'rgba(234, 179, 8, 0.15)',
                                color: '#eab308',
                                borderColor: 'rgba(234, 179, 8, 0.35)',
                                fontWeight: 700,
                              }}
                            >
                              ⏸️ PAUSED (was {formatScheduleDate(item.scheduled_at_utc)})
                            </span>
                          ) : (
                            <span
                              className="chip"
                              style={{
                                background: 'var(--info-dim)',
                                color: 'var(--info)',
                                borderColor: 'var(--info-border)',
                                fontWeight: 700,
                              }}
                            >
                              🕒 {formatScheduleDate(item.scheduled_at_utc)}
                            </span>
                          )}
                          <span className="chip">{item.project_name}</span>
                          <Badge status={item.short_type} label={item.short_type} />
                          <span className="chip" style={{ textTransform: 'uppercase' }}>
                            {item.language === 'hi' ? '🇮🇳 HI' : '🇬🇧 EN'}
                          </span>
                        </div>

                        <h4 style={{ margin: '0 0 4px', fontSize: 15, fontWeight: 700 }}>
                          {item.title}
                        </h4>
                        <div style={{ fontSize: 12, color: 'var(--text-3)' }}>
                          Source: {item.source_filename}
                        </div>
                      </div>
                    </div>

                    {/* Right: Actions */}
                    <div className="btn-row" style={{ flexShrink: 0 }}>
                      {item.schedule_state === 'paused' ? (
                        <button
                          type="button"
                          className="sm"
                          style={{
                            background: '#10b981',
                            color: '#fff',
                            fontWeight: 700,
                          }}
                          onClick={() => handleResumeSchedule(item)}
                          disabled={actionLoadingId === (item.schedule_id || item.short_id)}
                          title="Resume scheduled upload"
                        >
                          {actionLoadingId === (item.schedule_id || item.short_id) ? 'Resuming…' : '▶️ Resume Upload'}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="secondary sm"
                          style={{
                            color: '#f59e0b',
                            borderColor: '#f59e0b',
                            fontWeight: 700,
                          }}
                          onClick={() => handlePauseSchedule(item)}
                          disabled={actionLoadingId === (item.schedule_id || item.short_id)}
                          title="Pause this scheduled upload so it will not upload today"
                        >
                          {actionLoadingId === (item.schedule_id || item.short_id) ? 'Pausing…' : '⏸️ Pause Upload'}
                        </button>
                      )}
                      <Link
                        href={`/shorts/${item.short_id}`}
                        className="btn secondary sm"
                      >
                        View Short ↗
                      </Link>
                      <button
                        type="button"
                        className="sm"
                        style={{
                          background: 'linear-gradient(135deg, #e11d48 0%, #be123c 100%)',
                          color: '#fff',
                          fontWeight: 700,
                        }}
                        onClick={() => handlePublishNow(item)}
                        disabled={actionLoadingId === item.short_id}
                        title="Upload immediately to YouTube without waiting for schedule slot"
                      >
                        {actionLoadingId === item.short_id ? 'Publishing…' : '⚡ Publish Now'}
                      </button>
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ─────────────────────────────────────────────────────────────────────
          TAB 3: UPLOADED TO YOUTUBE
         ───────────────────────────────────────────────────────────────────── */}
      {activeTab === 'uploaded' && (
        <div>
          <div
            style={{
              padding: '10px 16px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--panel-2)',
              border: '1px solid var(--border)',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginBottom: 'var(--sp-4)',
              fontSize: 13,
              color: 'var(--text-2)',
            }}
          >
            <span>
              All published shorts across projects. After uploading to YouTube, you can safely <strong>Delete</strong> the local video files to free up disk storage.
            </span>
            <span className="chip score-good">Live on Channel</span>
          </div>

          {uploadedItems.length === 0 ? (
            <EmptyState
              title="No shorts published to YouTube yet."
              hint="When scheduled shorts reach their release time (or when you click Publish Now), they will appear here with live YouTube Shorts links and disk cleanup options."
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-3)' }}>
              {uploadedItems.map((item) => (
                <Card key={item.upload_id || item.short_id}>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 16,
                      flexWrap: 'wrap',
                    }}
                  >
                    {/* Left: Video & Details */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 16, flex: 1, minWidth: 280 }}>
                      <div
                        style={{
                          width: 80,
                          height: 110,
                          backgroundColor: '#0a0a0c',
                          borderRadius: 'var(--radius-xs)',
                          overflow: 'hidden',
                          flexShrink: 0,
                        }}
                      >
                        <video
                          key={item.short_id}
                          preload="metadata"
                          poster={`${API_URL}${item.thumbnail_url}`}
                          src={`${API_URL}${item.video_url}`}
                          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        />
                      </div>

                      <div style={{ flex: 1 }}>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 4 }}>
                          <span className="badge ok">✓ Uploaded</span>
                          <span className="chip">{item.project_name}</span>
                          <Badge status={item.short_type} label={item.short_type} />
                          <span className="chip" style={{ textTransform: 'uppercase' }}>
                            {item.language === 'hi' ? '🇮🇳 HI' : '🇬🇧 EN'}
                          </span>
                        </div>

                        <h4 style={{ margin: '0 0 4px', fontSize: 15, fontWeight: 700 }}>
                          {item.title}
                        </h4>

                        <div style={{ display: 'flex', gap: 12, alignItems: 'center', fontSize: 12, color: 'var(--text-3)' }}>
                          <span>Published: {formatScheduleDate(item.uploaded_at)}</span>
                          <span>•</span>
                          <a
                            href={item.youtube_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{
                              color: '#ff0000',
                              fontWeight: 600,
                              textDecoration: 'none',
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 4,
                            }}
                          >
                            ▶ Watch on YouTube Shorts ↗
                          </a>
                        </div>
                      </div>
                    </div>

                    {/* Right: Actions */}
                    <div className="btn-row" style={{ flexShrink: 0 }}>
                      <a
                        href={item.youtube_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="btn sm"
                        style={{
                          backgroundColor: '#ff0000',
                          color: '#fff',
                          fontWeight: 700,
                        }}
                      >
                        Open on YouTube ↗
                      </a>
                      <button
                        type="button"
                        className="danger sm"
                        onClick={() => setDeletingItem(item)}
                        disabled={actionLoadingId === item.short_id}
                        title="Delete rendered video from disk and database to reclaim storage"
                      >
                        🗑️ Delete Local File
                      </button>
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ─────────────────────────────────────────────────────────────────────
          MODAL: EDIT METADATA BEFORE APPROVAL
         ───────────────────────────────────────────────────────────────────── */}
      {editingItem && (
        <dialog
          className="confirm-dialog gen-config-dialog"
          open
          onClose={() => setEditingItem(null)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setEditingItem(null);
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
            <h3 style={{ margin: 0, fontSize: 17, fontWeight: 700 }}>✎ Edit Metadata & Schedule</h3>
            <button
              type="button"
              className="ghost sm"
              onClick={() => setEditingItem(null)}
            >
              ✕
            </button>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="field">
              <label htmlFor="meta-title">Short Title</label>
              <input
                id="meta-title"
                type="text"
                value={editingItem.title}
                onChange={(e) => setEditingItem({ ...editingItem, title: e.target.value })}
              />
            </div>

            <div className="field">
              <label htmlFor="meta-desc">Description</label>
              <textarea
                id="meta-desc"
                rows={3}
                value={editingItem.description}
                onChange={(e) => setEditingItem({ ...editingItem, description: e.target.value })}
              />
            </div>

            <div className="field">
              <label htmlFor="meta-tags">Tags (comma-separated)</label>
              <input
                id="meta-tags"
                type="text"
                value={editingItem.tags}
                onChange={(e) => setEditingItem({ ...editingItem, tags: e.target.value })}
              />
            </div>

            <div className="field">
              <label htmlFor="meta-pinned">Pinned Comment</label>
              <textarea
                id="meta-pinned"
                rows={3}
                value={editingItem.pinnedComment}
                onChange={(e) => setEditingItem({ ...editingItem, pinnedComment: e.target.value })}
              />
            </div>

            <div className="field">
              <label htmlFor="meta-privacy">YouTube Privacy</label>
              <select
                id="meta-privacy"
                value={editingItem.privacyStatus}
                onChange={(e) => setEditingItem({ ...editingItem, privacyStatus: e.target.value })}
              >
                <option value="public">Public</option>
                <option value="unlisted">Unlisted</option>
                <option value="private">Private</option>
              </select>
            </div>

            <div className="field">
              <label>YouTube Category</label>
              <div
                style={{
                  padding: '8px 12px',
                  background: 'var(--panel-2)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 13,
                  color: 'var(--text)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                }}
              >
                <span>🎭</span>
                <strong>Entertainment</strong>
                <span style={{ fontSize: 11, color: 'var(--text-3)' }}>
                  (YouTube Category ID: 24 &bull; Auto-assigned)
                </span>
              </div>
            </div>
          </div>

          <div className="btn-row" style={{ marginTop: 20, justifyContent: 'flex-end', gap: 10 }}>
            <button type="button" className="ghost" onClick={() => setEditingItem(null)}>
              Cancel
            </button>
            <button
              type="button"
              style={{
                background: 'linear-gradient(135deg, var(--ok) 0%, #15803d 100%)',
                color: '#fff',
                fontWeight: 700,
              }}
              onClick={() => {
                const item = reviewItems.find((r) => r.id === editingItem.shortId);
                if (item) handleApprove(item, editingItem);
              }}
              disabled={actionLoadingId === editingItem.shortId}
            >
              ✓ Save & Queue for Daily 3
            </button>
          </div>
        </dialog>
      )}

      {/* ─────────────────────────────────────────────────────────────────────
          MODAL: REJECT SHORT
         ───────────────────────────────────────────────────────────────────── */}
      {rejectingItem && (
        <dialog
          className="confirm-dialog"
          open
          onClose={() => setRejectingItem(null)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setRejectingItem(null);
          }}
        >
          <h3 style={{ margin: '0 0 10px', fontSize: 17, fontWeight: 700 }}>✕ Reject Short</h3>
          <p style={{ margin: '0 0 14px', fontSize: 13, color: 'var(--text-2)' }}>
            Are you sure you want to reject &ldquo;<strong>{rejectingItem.title}</strong>&rdquo;? It will be removed from the review queue and won&apos;t be scheduled.
          </p>

          <div className="field">
            <label htmlFor="reject-reason">Reason (optional)</label>
            <input
              id="reject-reason"
              type="text"
              value={rejectingItem.reason}
              onChange={(e) => setRejectingItem({ ...rejectingItem, reason: e.target.value })}
              placeholder="e.g. Inappropriate audio cut, blur framing issue"
            />
          </div>

          <div className="btn-row" style={{ marginTop: 18, justifyContent: 'flex-end', gap: 10 }}>
            <button type="button" className="ghost" onClick={() => setRejectingItem(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="danger"
              onClick={handleReject}
              disabled={actionLoadingId === rejectingItem.shortId}
            >
              Confirm Rejection
            </button>
          </div>
        </dialog>
      )}

      {/* ─────────────────────────────────────────────────────────────────────
          MODAL: DELETE SHORT (CLEANUP STORAGE)
         ───────────────────────────────────────────────────────────────────── */}
      {deletingItem && (
        <dialog
          className="confirm-dialog"
          open
          onClose={() => setDeletingItem(null)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setDeletingItem(null);
          }}
        >
          <h3 style={{ margin: '0 0 10px', fontSize: 17, fontWeight: 700, color: 'var(--err)' }}>
            🗑️ Delete Local Video File?
          </h3>
          <p style={{ margin: '0 0 12px', fontSize: 13, color: 'var(--text-2)', lineHeight: 1.5 }}>
            This will permanently delete the local MP4 render of &ldquo;<strong>{deletingItem.title}</strong>&rdquo; from disk to free up storage space.
          </p>
          <div
            style={{
              padding: '10px 14px',
              borderRadius: 6,
              background: 'var(--panel-2)',
              fontSize: 12,
              color: 'var(--text-2)',
              marginBottom: 16,
            }}
          >
            ✓ <strong>Your YouTube upload is safe:</strong> The live video at{' '}
            <span style={{ color: 'var(--accent)' }}>youtube.com/shorts/{deletingItem.youtube_video_id}</span> will remain published and unaffected.
          </div>

          <div className="btn-row" style={{ justifyContent: 'flex-end', gap: 10 }}>
            <button type="button" className="ghost" onClick={() => setDeletingItem(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="danger"
              onClick={handleDeleteShort}
              disabled={actionLoadingId === deletingItem.short_id}
            >
              {actionLoadingId === deletingItem.short_id ? 'Deleting…' : 'Delete Local File'}
            </button>
          </div>
        </dialog>
      )}

      {/* ─────────────────────────────────────────────────────────────────────
          MODAL: CADENCE SETTINGS
         ───────────────────────────────────────────────────────────────────── */}
      {settingsOpen && (
        <dialog
          className="confirm-dialog"
          open
          onClose={() => setSettingsOpen(false)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setSettingsOpen(false);
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
            <h3 style={{ margin: 0, fontSize: 17, fontWeight: 700 }}>⚙ Publishing Cadence Settings</h3>
            <button type="button" className="ghost sm" onClick={() => setSettingsOpen(false)}>
              ✕
            </button>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="field">
              <label htmlFor="cadence-target">Daily Target Uploads</label>
              <input
                id="cadence-target"
                type="number"
                min={1}
                max={10}
                value={configForm.daily_target}
                onChange={(e) =>
                  setConfigForm({ ...configForm, daily_target: Math.max(1, Number(e.target.value) || 3) })
                }
              />
              <div style={{ fontSize: 11, color: 'var(--text-3)', marginTop: 4 }}>
                Recommended: 3 shorts per day for optimal YouTube algorithm reach
              </div>
            </div>

            <div className="field">
              <label htmlFor="cadence-slots">Publishing Time Slots (24h, comma-separated)</label>
              <input
                id="cadence-slots"
                type="text"
                value={configForm.time_slots.join(', ')}
                onChange={(e) =>
                  setConfigForm({
                    ...configForm,
                    time_slots: e.target.value
                      .split(',')
                      .map((s) => s.trim())
                      .filter(Boolean),
                  })
                }
              />
              <div style={{ fontSize: 11, color: 'var(--text-3)', marginTop: 4 }}>
                Default: 09:30, 14:30, 19:30 (Morning, Afternoon, Evening prime slots)
              </div>
            </div>

            <div className="field">
              <label htmlFor="cadence-tz">Timezone</label>
              <input
                id="cadence-tz"
                type="text"
                value={configForm.timezone}
                onChange={(e) => setConfigForm({ ...configForm, timezone: e.target.value })}
              />
              <div style={{ fontSize: 11, color: 'var(--text-3)', marginTop: 4 }}>
                e.g. Asia/Kolkata, UTC, America/New_York
              </div>
            </div>
          </div>

          <div className="btn-row" style={{ marginTop: 20, justifyContent: 'flex-end', gap: 10 }}>
            <button type="button" className="ghost" onClick={() => setSettingsOpen(false)}>
              Cancel
            </button>
            <button type="button" onClick={handleSaveConfig}>
              Save Cadence
            </button>
          </div>
        </dialog>
      )}
    </div>
  );
}
