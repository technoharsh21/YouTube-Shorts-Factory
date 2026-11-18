'use client';

import React, { useState, useRef, useEffect } from 'react';
import { mediaUrl } from '@/lib/api';

export type TimelineCut = {
  start_s: number;
  end_s: number;
  label?: string;
};

export interface TimelineSectionEditorProps {
  cuts: TimelineCut[];
  onChange: (cuts: TimelineCut[]) => void;
  sourceDurationS?: number | null;
  sourceId?: string | null;
  videoUrl?: string | null;
  disabled?: boolean;
}

/** Formats seconds into MM:SS (or HH:MM:SS if >= 3600s), with optional subsecond precision. */
export function formatTimestamp(seconds: number, includeSubseconds = false): string {
  if (isNaN(seconds) || seconds < 0) return '00:00';
  const total = Math.floor(seconds);
  const sub = Math.floor((seconds % 1) * 10);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const secStr = s.toString().padStart(2, '0') + (includeSubseconds ? `.${sub}` : '');
  if (h > 0) {
    return `${h}:${m.toString().padStart(2, '0')}:${secStr}`;
  }
  return `${m.toString().padStart(2, '0')}:${secStr}`;
}

/** Parses timestamp string (MM:SS, HH:MM:SS, or raw seconds) to seconds. */
export function parseTimestamp(input: string): number | null {
  const trimmed = input.trim();
  if (!trimmed) return null;
  // Raw seconds number
  if (/^\d+(\.\d+)?$/.test(trimmed)) {
    return Math.max(0, parseFloat(trimmed));
  }
  // MM:SS or HH:MM:SS
  const parts = trimmed.split(':').map(Number);
  if (parts.some(isNaN)) return null;
  if (parts.length === 2) {
    return Math.max(0, parts[0] * 60 + parts[1]);
  }
  if (parts.length === 3) {
    return Math.max(0, parts[0] * 3600 + parts[1] * 60 + parts[2]);
  }
  return null;
}

function formatTimestampInput(value: string): string {
  if (!/^\d{3,}$/.test(value)) return value;
  if (value.length > 4) return `${value.slice(0, -4)}:${value.slice(-4, -2)}:${value.slice(-2)}`;
  return `${value.slice(0, 2)}:${value.slice(2)}`;
}

export function TimelineSectionEditor({
  cuts = [],
  onChange,
  sourceDurationS,
  sourceId,
  videoUrl,
  disabled = false,
}: TimelineSectionEditorProps) {
  const [newStart, setNewStart] = useState('01:30');
  const [newEnd, setNewEnd] = useState('03:00');
  const [newLabel, setNewLabel] = useState('Opening Theme');
  const [error, setError] = useState<string | null>(null);

  // Live video preview state
  const videoRef = useRef<HTMLVideoElement>(null);
  const timelineBarRef = useRef<HTMLDivElement>(null);
  const [currentTime, setCurrentTime] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [showPreview, setShowPreview] = useState<boolean>(true);
  const [hoverTime, setHoverTime] = useState<number | null>(null);
  const [videoDuration, setVideoDuration] = useState<number | null>(null);
  const [copiedStart, setCopiedStart] = useState<boolean>(false);
  const [copiedEnd, setCopiedEnd] = useState<boolean>(false);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(true);

  // Compute resolved stream URL
  const resolvedVideoUrl = videoUrl || (sourceId ? mediaUrl(`/sources/${sourceId}/media/video`) : null);

  const effectiveDuration = sourceDurationS && sourceDurationS > 0
    ? sourceDurationS
    : (videoDuration && videoDuration > 0
      ? videoDuration
      : Math.max(1200, ...cuts.map((c) => c.end_s + 120)));

  // Sync playback rate to video element
  useEffect(() => {
    if (videoRef.current) {
      videoRef.current.playbackRate = playbackRate;
    }
  }, [playbackRate]);

  // Video timeupdate & state handlers
  const handleTimeUpdate = () => {
    if (videoRef.current) {
      setCurrentTime(videoRef.current.currentTime);
    }
  };

  const handleLoadedMetadata = () => {
    setVideoError(null);
    if (videoRef.current && videoRef.current.duration) {
      setVideoDuration(videoRef.current.duration);
    }
  };

  const seekTo = (sec: number, autoPlay = false) => {
    const clamped = Math.max(0, Math.min(effectiveDuration, sec));
    if (videoRef.current) {
      videoRef.current.currentTime = clamped;
      if (autoPlay) {
        videoRef.current.play().catch(() => {});
      }
    }
    setCurrentTime(clamped);
  };

  const stepSeconds = (delta: number) => {
    if (videoRef.current) {
      const target = Math.max(0, Math.min(effectiveDuration, videoRef.current.currentTime + delta));
      videoRef.current.currentTime = target;
      setCurrentTime(target);
    } else {
      setCurrentTime((prev) => Math.max(0, Math.min(effectiveDuration, prev + delta)));
    }
  };

  const togglePlay = () => {
    if (!videoRef.current) return;
    if (videoRef.current.paused) {
      videoRef.current.play().catch((err) => {
        console.warn('Video play error:', err);
      });
    } else {
      videoRef.current.pause();
    }
  };

  // Timeline bar click/hover handlers for scrubbing
  const handleBarClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!timelineBarRef.current || !effectiveDuration) return;
    const rect = timelineBarRef.current.getBoundingClientRect();
    const clickX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
    const pct = clickX / rect.width;
    const seekTime = pct * effectiveDuration;
    seekTo(seekTime);
  };

  const handleBarMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!timelineBarRef.current || !effectiveDuration) return;
    const rect = timelineBarRef.current.getBoundingClientRect();
    const clickX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
    setHoverTime((clickX / rect.width) * effectiveDuration);
  };

  const handleBarMouseLeave = () => {
    setHoverTime(null);
  };

  // 1-Click boundary capture buttons
  const handleSetCurrentAsStart = () => {
    const ts = formatTimestamp(currentTime, true);
    setNewStart(ts);
    setCopiedStart(true);
    setTimeout(() => setCopiedStart(false), 1500);
  };

  const handleSetCurrentAsEnd = () => {
    const ts = formatTimestamp(currentTime, true);
    setNewEnd(ts);
    setCopiedEnd(true);
    setTimeout(() => setCopiedEnd(false), 1500);
  };

  function handleAddCut(startS: number, endS: number, label: string) {
    if (endS <= startS) {
      setError('End time must be after start time.');
      return;
    }
    setError(null);
    const updated = [...cuts, { start_s: Math.round(startS * 10) / 10, end_s: Math.round(endS * 10) / 10, label }];
    // Sort chronologically
    updated.sort((a, b) => a.start_s - b.start_s);
    onChange(updated);
  }

  function handleAddFromInputs() {
    const s = parseTimestamp(newStart);
    const e = parseTimestamp(newEnd);
    if (s === null || e === null) {
      setError('Please enter valid timestamps in MM:SS format (e.g. 01:30).');
      return;
    }
    handleAddCut(s, e, newLabel || 'Cut');
  }

  function handleRemoveCut(index: number) {
    const updated = cuts.filter((_, i) => i !== index);
    onChange(updated);
  }

  // Calculate kept duration
  const totalCutDuration = cuts.reduce((acc, c) => acc + Math.max(0, c.end_s - c.start_s), 0);
  const keptDuration = Math.max(0, effectiveDuration - totalCutDuration);

  return (
    <div className="timeline-section-editor" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* Header with Title, Badges, and Live Preview Toggle */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
        <div style={{ fontSize: 13, fontWeight: 700, display: 'flex', alignItems: 'center', gap: 6 }}>
          <span>✂️ Timeline Sections & Crop Cuts</span>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 500,
              padding: '1px 6px',
              borderRadius: 4,
              background: cuts.length > 0 ? 'rgba(239, 68, 68, 0.15)' : 'rgba(255, 255, 255, 0.08)',
              color: cuts.length > 0 ? '#f87171' : 'var(--muted)',
            }}
          >
            {cuts.length === 0 ? 'Full video sampled' : `${cuts.length} cut${cuts.length > 1 ? 's' : ''} active`}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 11 }}>
          <span style={{ color: 'var(--muted)' }}>
            Kept story: <strong style={{ color: '#22c55e' }}>{formatTimestamp(keptDuration)}</strong>
            {effectiveDuration ? ` / ${formatTimestamp(effectiveDuration)}` : ''}
          </span>
          {resolvedVideoUrl && (
            <button
              type="button"
              onClick={() => setShowPreview((prev) => !prev)}
              className="chip ghost"
              style={{ padding: '2px 8px', fontSize: 10.5, display: 'flex', alignItems: 'center', gap: 4 }}
            >
              <span>{showPreview ? '🙈 Hide Video' : '👁️ Show Live Video'}</span>
            </button>
          )}
        </div>
      </div>

      {/* ── LIVE VIDEO PREVIEW PLAYER (With Scrubbing & Inspection Controls) ── */}
      {resolvedVideoUrl && showPreview && (
        <div
          style={{
            background: 'var(--panel-2, #0f172a)',
            border: '1px solid var(--border)',
            borderRadius: 8,
            overflow: 'hidden',
            padding: 10,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
            <div style={{ fontSize: 11.5, fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6 }}>
              <span style={{ color: '#38bdf8' }}>🎥 Live Video Crop Preview</span>
              <span style={{ fontSize: 10, color: 'var(--muted)', fontWeight: 400 }}>
                (Inspect frames to find exact intro/outro seconds)
              </span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              {[1, 1.5, 2].map((rate) => (
                <button
                  key={rate}
                  type="button"
                  className={`chip ${playbackRate === rate ? 'active' : 'ghost'}`}
                  style={{ padding: '1px 6px', fontSize: 10 }}
                  onClick={() => setPlaybackRate(rate)}
                >
                  {rate}x
                </button>
              ))}
            </div>
          </div>

          <div
            style={{
              position: 'relative',
              background: '#000',
              borderRadius: 6,
              overflow: 'hidden',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'center',
              alignItems: 'center',
               minHeight: 220,
               maxHeight: '70vh',
            }}
          >
            <video
              ref={videoRef}
              key={resolvedVideoUrl}
              src={resolvedVideoUrl}
              playsInline
              controls
              preload="metadata"
              onLoadStart={() => { setPreviewLoading(true); setVideoError(null); }}
              onTimeUpdate={handleTimeUpdate}
              onLoadedMetadata={handleLoadedMetadata}
              onCanPlay={() => setPreviewLoading(false)}
              onPlay={() => setIsPlaying(true)}
              onPause={() => setIsPlaying(false)}
              onError={(e) => {
                setPreviewLoading(false);
                const target = e.currentTarget;
                const code = target.error ? target.error.code : 0;
                setVideoError(`Video preview unavailable (code ${code}). Click reload to retry.`);
              }}
              style={{
                width: '100%',
                maxWidth: '100%',
                maxHeight: '70vh',
                objectFit: 'contain',
                background: '#000',
              }}
            />

            {previewLoading && !videoError && (
              <div role="status" className="timeline-preview-loading">
                Preparing browser-friendly video preview… Long videos may take a few minutes.
              </div>
            )}

            {videoError && (
              <div
                style={{
                  position: 'absolute',
                  inset: 0,
                  background: 'rgba(0,0,0,0.85)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 8,
                  padding: 16,
                  textAlign: 'center',
                }}
              >
                <div style={{ color: '#f87171', fontSize: 12 }}>⚠️ {videoError}</div>
                <button
                  type="button"
                  className="chip active"
                  onClick={() => {
                    setVideoError(null);
                    if (videoRef.current) {
                      videoRef.current.load();
                    }
                  }}
                  style={{ fontSize: 11, padding: '4px 10px' }}
                >
                  🔄 Reload Video
                </button>
              </div>
            )}
          </div>

          {/* Video Scrubbing & Boundary Capture Control Bar */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginTop: 10,
              gap: 8,
              flexWrap: 'wrap',
            }}
          >
            {/* Step buttons and Current Time Counter */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                onClick={() => stepSeconds(-5)}
                className="chip ghost"
                style={{ padding: '3px 8px', fontSize: 11 }}
                title="Jump back 5 seconds"
              >
                -5s
              </button>
              <button
                type="button"
                onClick={() => stepSeconds(-1)}
                className="chip ghost"
                style={{ padding: '3px 8px', fontSize: 11 }}
                title="Jump back 1 second"
              >
                -1s
              </button>
              <button
                type="button"
                onClick={togglePlay}
                disabled={previewLoading || !!videoError}
                className="chip active"
                style={{ padding: '3px 10px', fontSize: 11, fontWeight: 600 }}
              >
                {isPlaying ? '⏸ Pause' : '▶ Play'}
              </button>
              <button
                type="button"
                onClick={() => stepSeconds(1)}
                className="chip ghost"
                style={{ padding: '3px 8px', fontSize: 11 }}
                title="Jump forward 1 second"
              >
                +1s
              </button>
              <button
                type="button"
                onClick={() => stepSeconds(5)}
                className="chip ghost"
                style={{ padding: '3px 8px', fontSize: 11 }}
                title="Jump forward 5 seconds"
              >
                +5s
              </button>

              <div
                className="mono"
                style={{
                  fontSize: 13,
                  fontWeight: 700,
                  color: '#38bdf8',
                  background: 'rgba(56, 189, 248, 0.12)',
                  padding: '2px 8px',
                  borderRadius: 4,
                  border: '1px solid rgba(56, 189, 248, 0.25)',
                  marginLeft: 4,
                }}
                title="Current playback timestamp (with tenths of a second)"
              >
                ⏱️ {formatTimestamp(currentTime, true)}
              </div>
            </div>

            {/* Direct Boundary Capture Action Buttons */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                onClick={handleSetCurrentAsStart}
                className="chip"
                style={{
                  padding: '4px 10px',
                  fontSize: 11,
                  fontWeight: 600,
                  background: copiedStart ? 'rgba(34, 197, 94, 0.25)' : 'rgba(255, 255, 255, 0.08)',
                  color: copiedStart ? '#22c55e' : 'var(--text)',
                  border: copiedStart ? '1px solid #22c55e' : '1px solid var(--border)',
                  cursor: 'pointer',
                  transition: 'all 0.15s ease',
                }}
                title={`Set Cut Start to current video time (${formatTimestamp(currentTime, true)})`}
              >
                {copiedStart ? '✓ Set Start!' : `📍 Set Start (${formatTimestamp(currentTime, true)})`}
              </button>
              <button
                type="button"
                onClick={handleSetCurrentAsEnd}
                className="chip"
                style={{
                  padding: '4px 10px',
                  fontSize: 11,
                  fontWeight: 600,
                  background: copiedEnd ? 'rgba(34, 197, 94, 0.25)' : 'rgba(255, 255, 255, 0.08)',
                  color: copiedEnd ? '#22c55e' : 'var(--text)',
                  border: copiedEnd ? '1px solid #22c55e' : '1px solid var(--border)',
                  cursor: 'pointer',
                  transition: 'all 0.15s ease',
                }}
                title={`Set Cut End to current video time (${formatTimestamp(currentTime, true)})`}
              >
                {copiedEnd ? '✓ Set End!' : `🏁 Set End (${formatTimestamp(currentTime, true)})`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Visual Interactive Timeline Bar with Real-Time Playhead */}
      <div style={{ position: 'relative', marginTop: 2 }}>
        {/* Hover timestamp tooltip */}
        {hoverTime !== null && effectiveDuration > 0 && (
          <div
            style={{
              position: 'absolute',
              left: `${Math.min(94, Math.max(6, (hoverTime / effectiveDuration) * 100))}%`,
              top: -24,
              transform: 'translateX(-50%)',
              background: '#0f172a',
              border: '1px solid #38bdf8',
              color: '#38bdf8',
              padding: '1px 6px',
              borderRadius: 4,
              fontSize: 10,
              fontWeight: 700,
              whiteSpace: 'nowrap',
              pointerEvents: 'none',
              zIndex: 20,
              boxShadow: '0 2px 8px rgba(0,0,0,0.5)',
            }}
          >
            Seek: {formatTimestamp(hoverTime)}
          </div>
        )}

        <div
          ref={timelineBarRef}
          onClick={handleBarClick}
          onMouseMove={handleBarMouseMove}
          onMouseLeave={handleBarMouseLeave}
          style={{
            width: '100%',
            height: 22,
            borderRadius: 5,
            background: 'rgba(34, 197, 94, 0.25)',
            border: '1px solid rgba(34, 197, 94, 0.5)',
            position: 'relative',
            overflow: 'hidden',
            display: 'flex',
            alignItems: 'center',
            cursor: 'pointer',
          }}
          title="Click or scrub along the timeline bar to jump the video player directly to that time. Green = Kept story. Red stripes = Excluded cuts."
        >
          {/* Kept story indicator hint text inside bar */}
          <span
            style={{
              position: 'absolute',
              left: 8,
              fontSize: 9.5,
              fontWeight: 600,
              color: 'rgba(255, 255, 255, 0.5)',
              pointerEvents: 'none',
              userSelect: 'none',
              zIndex: 1,
            }}
          >
            STORY FOOTAGE
          </span>

          {/* Excluded Cuts Overlays */}
          {cuts.map((c, i) => {
            const leftPct = Math.min(100, Math.max(0, (c.start_s / effectiveDuration) * 100));
            const widthPct = Math.min(100 - leftPct, Math.max(0.6, ((c.end_s - c.start_s) / effectiveDuration) * 100));
            return (
              <div
                key={i}
                style={{
                  position: 'absolute',
                  left: `${leftPct}%`,
                  width: `${widthPct}%`,
                  height: '100%',
                  background: 'repeating-linear-gradient(45deg, #ef4444, #ef4444 6px, #dc2626 6px, #dc2626 12px)',
                  opacity: 0.88,
                  borderLeft: '1px solid #b91c1c',
                  borderRight: '1px solid #b91c1c',
                  zIndex: 2,
                }}
                title={`Cut #${i + 1}: ${formatTimestamp(c.start_s)} - ${formatTimestamp(c.end_s)} (${c.label || 'Excluded'})`}
              />
            );
          })}

          {/* Glowing Playhead Needle Indicator */}
          {effectiveDuration > 0 && (
            <div
              style={{
                position: 'absolute',
                left: `${Math.min(100, Math.max(0, (currentTime / effectiveDuration) * 100))}%`,
                top: 0,
                bottom: 0,
                width: 2,
                background: '#facc15',
                boxShadow: '0 0 6px rgba(250, 204, 21, 0.95)',
                zIndex: 6,
                pointerEvents: 'none',
              }}
            >
              <div
                style={{
                  position: 'absolute',
                  top: 0,
                  left: -3,
                  width: 8,
                  height: 4,
                  background: '#facc15',
                  borderRadius: '2px',
                }}
              />
            </div>
          )}
        </div>
      </div>

      {/* Active Cuts List (With 1-Click Jump-To-Cut Preview Buttons) */}
      {cuts.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {cuts.map((cut, index) => {
            const cutLen = Math.max(0, cut.end_s - cut.start_s);
            return (
              <div
                key={index}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  padding: '6px 10px',
                  borderRadius: 6,
                  background: 'var(--surface-2, rgba(255, 255, 255, 0.04))',
                  border: '1px solid var(--border, rgba(255, 255, 255, 0.08))',
                  fontSize: 12,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span
                    style={{
                      fontSize: 10,
                      fontWeight: 700,
                      textTransform: 'uppercase',
                      padding: '2px 5px',
                      borderRadius: 3,
                      background: 'rgba(239, 68, 68, 0.2)',
                      color: '#f87171',
                    }}
                  >
                    CUT #{index + 1}
                  </span>
                  <span className="mono" style={{ fontWeight: 600 }}>
                    {formatTimestamp(cut.start_s)} → {formatTimestamp(cut.end_s)}
                  </span>
                  <span style={{ fontSize: 11, color: 'var(--muted)' }}>
                    ({formatTimestamp(cutLen)})
                  </span>
                  {cut.label && (
                    <span
                      style={{
                        fontSize: 11,
                        color: 'var(--accent, #6366f1)',
                        background: 'rgba(99, 102, 241, 0.1)',
                        padding: '1px 6px',
                        borderRadius: 3,
                      }}
                    >
                      {cut.label}
                    </span>
                  )}
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  {resolvedVideoUrl && (
                    <>
                      <button
                        type="button"
                        onClick={() => seekTo(cut.start_s, true)}
                        className="chip ghost"
                        style={{ padding: '2px 6px', fontSize: 10.5 }}
                        title="Seek video to the start of this cut and play"
                      >
                        ▶ Jump Start
                      </button>
                      <button
                        type="button"
                        onClick={() => seekTo(Math.max(0, cut.end_s - 1.5), true)}
                        className="chip ghost"
                        style={{ padding: '2px 6px', fontSize: 10.5 }}
                        title="Seek video 1.5s before end of this cut to verify transition"
                      >
                        ▶ Jump End
                      </button>
                    </>
                  )}

                  <button
                    type="button"
                    onClick={() => handleRemoveCut(index)}
                    disabled={disabled}
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: 'var(--muted)',
                      cursor: disabled ? 'not-allowed' : 'pointer',
                      fontSize: 13,
                      padding: '2px 6px',
                    }}
                    title="Remove this cut"
                  >
                    ✕
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Quick Preset Buttons */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 11, color: 'var(--muted)', fontWeight: 600 }}>Quick Presets:</span>
        <button
          type="button"
          disabled={disabled}
          onClick={() => handleAddCut(90, 180, 'Opening Theme')}
          className="chip ghost"
          style={{ padding: '3px 7px', fontSize: 11, cursor: disabled ? 'not-allowed' : 'pointer' }}
          title="Cut out opening theme song (01:30 to 03:00) common in anime and episodic series"
        >
          + Mid-Intro (01:30 - 03:00)
        </button>
        <button
          type="button"
          disabled={disabled}
          onClick={() => handleAddCut(0, 90, 'Cold Intro')}
          className="chip ghost"
          style={{ padding: '3px 7px', fontSize: 11, cursor: disabled ? 'not-allowed' : 'pointer' }}
          title="Cut first 90 seconds from 00:00"
        >
          + Start Intro (00:00 - 01:30)
        </button>
        {effectiveDuration > 90 && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => handleAddCut(Math.max(0, effectiveDuration - 90), effectiveDuration, 'Ending Credits')}
            className="chip ghost"
            style={{ padding: '3px 7px', fontSize: 11, cursor: disabled ? 'not-allowed' : 'pointer' }}
            title="Cut last 90 seconds (credits / preview)"
          >
            + Outro Credits (Last 90s)
          </button>
        )}
        <button
          type="button"
          disabled={disabled}
          onClick={() => handleAddCut(660, 705, 'Mid-Ad / Bumper')}
          className="chip ghost"
          style={{ padding: '3px 7px', fontSize: 11, cursor: disabled ? 'not-allowed' : 'pointer' }}
          title="Cut commercial eye-catcher at 11:00 - 11:45"
        >
          + Mid-Ad (11:00 - 11:45)
        </button>
      </div>

      {/* Add Custom Cut Section Inputs */}
      <div
        className="timeline-cut-inputs"
        style={{
          display: 'grid',
          gridTemplateColumns: '1fr 1fr 1.5fr auto',
          gap: 6,
          alignItems: 'center',
          marginTop: 2,
        }}
      >
        <div>
          <label style={{ fontSize: 10.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
            Cut Start (MM:SS)
          </label>
          <input
            type="text"
            inputMode="numeric"
            placeholder="01:30"
            value={newStart}
            disabled={disabled}
            onChange={(e) => setNewStart(formatTimestampInput(e.target.value))}
            style={{ width: '100%', fontSize: 12, padding: '4px 8px' }}
          />
        </div>
        <div>
          <label style={{ fontSize: 10.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
            Cut End (MM:SS)
          </label>
          <input
            type="text"
            inputMode="numeric"
            placeholder="03:00"
            value={newEnd}
            disabled={disabled}
            onChange={(e) => setNewEnd(formatTimestampInput(e.target.value))}
            style={{ width: '100%', fontSize: 12, padding: '4px 8px' }}
          />
        </div>
        <div>
          <label style={{ fontSize: 10.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
            Section Label
          </label>
          <input
            type="text"
            placeholder="Opening Theme, Ad, etc."
            value={newLabel}
            disabled={disabled}
            onChange={(e) => setNewLabel(e.target.value)}
            style={{ width: '100%', fontSize: 12, padding: '4px 8px' }}
          />
        </div>
        <div style={{ paddingTop: 14 }}>
          <button
            type="button"
            onClick={handleAddFromInputs}
            disabled={disabled}
            className="chip active"
            style={{
              padding: '5px 12px',
              fontSize: 11.5,
              fontWeight: 600,
              cursor: disabled ? 'not-allowed' : 'pointer',
              whiteSpace: 'nowrap',
            }}
          >
            + Add Cut
          </button>
        </div>
      </div>

      {error && (
        <div style={{ fontSize: 11, color: '#f87171' }}>
          {error}
        </div>
      )}

      <div className="hint" style={{ fontSize: 10.5, color: 'var(--muted)', margin: 0 }}>
        💡 Click or scrub the timeline bar to jump the video player to any second. Use the <strong>Set Start</strong> and <strong>Set End</strong> buttons while watching to capture timestamps effortlessly without manual typing.
      </div>
    </div>
  );
}
