'use client';

import React, { useCallback, useRef, useState } from 'react';
import { API_URL } from '@/lib/api';

export type WatermarkCoords = {
  x: number;
  y: number;
  w: number;
  opacity: number;
};

export interface WatermarkPositionerProps {
  logoUrl?: string;
  channelName?: string;
  coords: WatermarkCoords;
  onChange: (coords: WatermarkCoords) => void;
  onSaveDefault?: () => void;
  savingDefault?: boolean;
  saveSuccess?: boolean;
  /** Active video framing strategy for live background preview */
  framing?:
    | 'centered'
    | 'smart'
    | 'full_bleed'
    | 'presentation'
    | 'top_bottom'
    | 'blurred_background'
    | 'custom_template'
    | string;
  windowX?: number;
  windowY?: number;
  windowW?: number;
  windowH?: number;
  templateThumbnail?: string;
  /** Whether watermark overlay is currently enabled */
  enabled?: boolean;
  onToggleEnabled?: (enabled: boolean) => void;
  /** Live preview for top viral hook headline banner */
  hookHeadline?: string;
  /** Horizontal X position for hook headline (default 540) */
  hookX?: number;
  /** Vertical Y position for hook headline (default 154) */
  hookY?: number;
  onHookPosChange?: (x: number, y: number) => void;
  onHookYChange?: (y: number) => void;
  /** Vertical Y position for karaoke subtitles (default 1420) */
  captionY?: number;
  onCaptionYChange?: (y: number) => void;
  /** Live preview for top series badge */
  seriesBadge?: string;
  /** Horizontal X position for series badge (default 65) */
  seriesBadgeX?: number;
  /** Vertical Y position for series badge (default 154) */
  seriesBadgeY?: number;
  onSeriesBadgePosChange?: (x: number, y: number) => void;
}

const PRESETS = [
  { label: 'Channel Default', x: 12, y: 663 },
  { label: 'Top-Left', x: 60, y: 130 },
  { label: 'Top-Right', x: 880, y: 130 },
  { label: 'Center', x: 470, y: 890 },
  { label: 'Bottom-Left', x: 60, y: 1400 },
];

const SIZE_PRESETS = [
  { label: 'S (100px)', w: 100 },
  { label: 'M (140px)', w: 140 },
  { label: 'L (200px)', w: 200 },
  { label: 'XL (280px)', w: 280 },
];

type ResizeCorner = 'se' | 'sw' | 'ne' | 'nw';

export function WatermarkPositioner({
  logoUrl,
  channelName = 'Harsh Gaming',
  coords,
  onChange,
  onSaveDefault,
  savingDefault = false,
  saveSuccess = false,
  framing = 'centered',
  windowX = 0,
  windowY = 656,
  windowW = 1080,
  windowH = 608,
  templateThumbnail,
  enabled = true,
  onToggleEnabled,
  hookHeadline,
  hookX,
  hookY,
  onHookPosChange,
  onHookYChange,
  captionY,
  onCaptionYChange,
  seriesBadge,
  seriesBadgeX,
  seriesBadgeY,
  onSeriesBadgePosChange,
}: WatermarkPositionerProps) {
  const canvasRef = useRef<HTMLDivElement>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [activeResizeCorner, setActiveResizeCorner] = useState<ResizeCorner | null>(null);

  const [isDraggingHook, setIsDraggingHook] = useState(false);
  const dragHookStartRef = useRef<{ mouseX: number; mouseY: number; startX: number; startY: number } | null>(null);

  const [isDraggingBadge, setIsDraggingBadge] = useState(false);
  const dragBadgeStartRef = useRef<{ mouseX: number; mouseY: number; startX: number; startY: number } | null>(null);

  const [isDraggingCaption, setIsDraggingCaption] = useState(false);
  const dragCaptionStartRef = useRef<{ mouseY: number; startY: number } | null>(null);

  const activeHookX = hookX ?? 540;
  const activeHookY = hookY ?? 154;
  const activeBadgeX = seriesBadgeX ?? 65;
  const activeBadgeY = seriesBadgeY ?? 154;
  const activeCaptionY = captionY ?? 1420;

  // Aspect ratio (width / height): auto-detected when logo image loads, defaults to 1.0 (square) or 2.0 (badge)
  const [aspectRatio, setAspectRatio] = useState<number>(1.0);
  const [imageError, setImageError] = useState(false);

  // Ensure logo URL has full API origin if relative
  const resolvedLogoUrl = logoUrl && !imageError
    ? logoUrl.startsWith('http') || logoUrl.startsWith('data:')
      ? logoUrl
      : `${API_URL}${logoUrl.startsWith('/') ? '' : '/'}${logoUrl}`
    : undefined;

  const dragStartRef = useRef<{
    mouseX: number;
    mouseY: number;
    startX: number;
    startY: number;
  } | null>(null);

  const resizeStartRef = useRef<{
    mouseX: number;
    mouseY: number;
    startX: number;
    startY: number;
    startW: number;
    corner: ResizeCorner;
  } | null>(null);

  const { x, y, w, opacity } = coords;

  // Active aspect ratio: natural ratio from image, or 2.0 for channel badge
  const effectiveAspect = aspectRatio > 0 ? aspectRatio : resolvedLogoUrl ? 1.0 : 2.0;
  // Dynamic reference height scaling proportionally with width
  const refH = Math.max(20, Math.round(w / effectiveAspect));

  /* ── 1. Image Load Handler (Natural Aspect Ratio) ────────────────────────── */
  const handleImageLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    const img = e.currentTarget;
    if (img.naturalWidth && img.naturalHeight) {
      const ratio = img.naturalWidth / img.naturalHeight;
      setAspectRatio(ratio);
    }
  };

  /* ── 2. Translation Dragging (Logo) ─────────────────────────────────────── */
  const handleLogoPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!enabled) return;
    e.stopPropagation();
    e.preventDefault();
    setIsDragging(true);
    dragStartRef.current = {
      mouseX: e.clientX,
      mouseY: e.clientY,
      startX: x,
      startY: y,
    };
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
  };

  /* ── 2b. Translation Dragging (Hook Banner) ─────────────────────────────── */
  const handleHookPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!onHookPosChange && !onHookYChange) return;
    e.stopPropagation();
    e.preventDefault();
    setIsDraggingHook(true);
    dragHookStartRef.current = {
      mouseX: e.clientX,
      mouseY: e.clientY,
      startX: activeHookX,
      startY: activeHookY,
    };
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
  };

  /* ── 2c. Translation Dragging (Series / Episode Badge) ───────────────────── */
  const handleBadgePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!onSeriesBadgePosChange) return;
    e.stopPropagation();
    e.preventDefault();
    setIsDraggingBadge(true);
    dragBadgeStartRef.current = {
      mouseX: e.clientX,
      mouseY: e.clientY,
      startX: activeBadgeX,
      startY: activeBadgeY,
    };
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
  };

  /* ── 2d. Translation Dragging (Subtitles Block) ─────────────────────────── */
  const handleCaptionPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!onCaptionYChange) return;
    e.stopPropagation();
    e.preventDefault();
    setIsDraggingCaption(true);
    dragCaptionStartRef.current = {
      mouseY: e.clientY,
      startY: activeCaptionY,
    };
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
  };

  /* ── 3. Corner Resizing / Zooming ────────────────────────────────────────── */
  const handleCornerPointerDown = (
    e: React.PointerEvent<HTMLDivElement>,
    corner: ResizeCorner
  ) => {
    if (!enabled) return;
    e.stopPropagation();
    e.preventDefault();
    setActiveResizeCorner(corner);
    resizeStartRef.current = {
      mouseX: e.clientX,
      mouseY: e.clientY,
      startX: x,
      startY: y,
      startW: w,
      corner,
    };
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
  };

  /* ── 4. Pointer Move Handler (Drag & Resize) ────────────────────────────── */
  const handlePointerMove = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (!canvasRef.current) return;
      const rect = canvasRef.current.getBoundingClientRect();
      const canvasW = rect.width;
      const canvasH = rect.height;

      // Handle corner resizing (proportional zoom in / zoom out)
      if (activeResizeCorner && resizeStartRef.current) {
        const deltaMouseX = e.clientX - resizeStartRef.current.mouseX;
        const deltaRefW = (deltaMouseX / canvasW) * 1080;

        if (activeResizeCorner === 'se' || activeResizeCorner === 'ne') {
          let newW = Math.round(resizeStartRef.current.startW + deltaRefW);
          newW = Math.max(50, Math.min(450, newW));
          newW = Math.min(newW, 1080 - resizeStartRef.current.startX);
          const computedH = Math.round(newW / effectiveAspect);
          const clampedY = Math.min(y, 1920 - computedH);
          onChange({ x: resizeStartRef.current.startX, y: clampedY, w: newW, opacity });
        } else if (activeResizeCorner === 'sw' || activeResizeCorner === 'nw') {
          let newW = Math.round(resizeStartRef.current.startW - deltaRefW);
          newW = Math.max(50, Math.min(450, newW));
          const newX = Math.round(
            Math.max(
              0,
              resizeStartRef.current.startX + (resizeStartRef.current.startW - newW)
            )
          );
          const computedH = Math.round(newW / effectiveAspect);
          const clampedY = Math.min(y, 1920 - computedH);
          onChange({ x: newX, y: clampedY, w: newW, opacity });
        }
        return;
      }

      // Handle translation dragging
      if (isDragging && dragStartRef.current) {
        const deltaMouseX = e.clientX - dragStartRef.current.mouseX;
        const deltaMouseY = e.clientY - dragStartRef.current.mouseY;

        const deltaRefX = (deltaMouseX / canvasW) * 1080;
        const deltaRefY = (deltaMouseY / canvasH) * 1920;

        const newX = Math.round(
          Math.max(0, Math.min(1080 - w, dragStartRef.current.startX + deltaRefX))
        );
        const newY = Math.round(
          Math.max(0, Math.min(1920 - refH, dragStartRef.current.startY + deltaRefY))
        );

        onChange({ x: newX, y: newY, w, opacity });
        return;
      }

      // Handle Hook Banner dragging (freely in X and Y)
      if (isDraggingHook && dragHookStartRef.current) {
        const deltaMouseX = e.clientX - dragHookStartRef.current.mouseX;
        const deltaMouseY = e.clientY - dragHookStartRef.current.mouseY;
        const deltaRefX = (deltaMouseX / canvasW) * 1080;
        const deltaRefY = (deltaMouseY / canvasH) * 1920;
        const newX = Math.round(Math.max(60, Math.min(1020, dragHookStartRef.current.startX + deltaRefX)));
        const newY = Math.round(Math.max(40, Math.min(1850, dragHookStartRef.current.startY + deltaRefY)));
        if (onHookPosChange) {
          onHookPosChange(newX, newY);
        } else if (onHookYChange) {
          onHookYChange(newY);
        }
        return;
      }

      // Handle Series Badge dragging (freely in X and Y, completely independent from hook banner)
      if (isDraggingBadge && dragBadgeStartRef.current && onSeriesBadgePosChange) {
        const deltaMouseX = e.clientX - dragBadgeStartRef.current.mouseX;
        const deltaMouseY = e.clientY - dragBadgeStartRef.current.mouseY;
        const deltaRefX = (deltaMouseX / canvasW) * 1080;
        const deltaRefY = (deltaMouseY / canvasH) * 1920;
        const newX = Math.round(Math.max(20, Math.min(1000, dragBadgeStartRef.current.startX + deltaRefX)));
        const newY = Math.round(Math.max(40, Math.min(1850, dragBadgeStartRef.current.startY + deltaRefY)));
        onSeriesBadgePosChange(newX, newY);
        return;
      }

      // Handle Subtitles Block dragging
      if (isDraggingCaption && dragCaptionStartRef.current && onCaptionYChange) {
        const deltaMouseY = e.clientY - dragCaptionStartRef.current.mouseY;
        const deltaRefY = (deltaMouseY / canvasH) * 1920;
        const newY = Math.round(Math.max(700, Math.min(1720, dragCaptionStartRef.current.startY + deltaRefY)));
        onCaptionYChange(newY);
        return;
      }
    },
    [
      activeResizeCorner,
      isDragging,
      isDraggingHook,
      isDraggingBadge,
      isDraggingCaption,
      x,
      y,
      w,
      opacity,
      refH,
      effectiveAspect,
      onChange,
      onHookPosChange,
      onHookYChange,
      onSeriesBadgePosChange,
      onCaptionYChange,
    ]
  );

  /* ── 5. Pointer Up Handler ──────────────────────────────────────────────── */
  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (isDragging) {
      setIsDragging(false);
      dragStartRef.current = null;
      try {
        (e.target as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    if (isDraggingHook) {
      setIsDraggingHook(false);
      dragHookStartRef.current = null;
      try {
        (e.target as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    if (isDraggingBadge) {
      setIsDraggingBadge(false);
      dragBadgeStartRef.current = null;
      try {
        (e.target as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    if (isDraggingCaption) {
      setIsDraggingCaption(false);
      dragCaptionStartRef.current = null;
      try {
        (e.target as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    if (activeResizeCorner) {
      setActiveResizeCorner(null);
      resizeStartRef.current = null;
      try {
        (e.target as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
  };

  /* ── 6. Mouse Wheel Zoom (Scroll over logo zooms both width and height) ──── */
  const handleWheelZoom = (e: React.WheelEvent<HTMLDivElement>) => {
    if (!enabled) return;
    e.preventDefault();
    e.stopPropagation();
    const step = e.deltaY < 0 ? 15 : -15;
    const newW = Math.round(
      Math.max(50, Math.min(450, Math.min(1080 - x, w + step)))
    );
    if (newW !== w) {
      const computedH = Math.round(newW / effectiveAspect);
      const clampedY = Math.min(y, 1920 - computedH);
      onChange({ x, y: clampedY, w: newW, opacity });
    }
  };

  /* ── 7. Zoom In & Zoom Out Buttons ──────────────────────────────────────── */
  const handleZoomIn = () => {
    const newW = Math.round(Math.min(450, Math.min(1080 - x, w + 20)));
    const computedH = Math.round(newW / effectiveAspect);
    const clampedY = Math.min(y, 1920 - computedH);
    onChange({ x, y: clampedY, w: newW, opacity });
  };

  const handleZoomOut = () => {
    const newW = Math.round(Math.max(50, w - 20));
    const computedH = Math.round(newW / effectiveAspect);
    const clampedY = Math.min(y, 1920 - computedH);
    onChange({ x, y: clampedY, w: newW, opacity });
  };

  // Convert reference 1080x1920 coords to %
  const leftPct = (x / 1080) * 100;
  const topPct = (y / 1920) * 100;
  const widthPct = (w / 1080) * 100;
  const heightPct = (refH / 1920) * 100;

  // Framing layout flags
  const isCentered = framing === 'centered' || framing === 'blurred_background';
  const isSmart = framing === 'smart';
  const isFullBleed = framing === 'full_bleed';
  const isPresentation = framing === 'presentation' || framing === 'card';
  const isTopBottom = framing === 'top_bottom';
  const isCustomTemplate = framing === 'custom_template';

  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: 20,
        alignItems: 'flex-start',
        background: 'var(--surface, rgba(20,20,30,0.5))',
        border: '1px solid var(--border, rgba(255,255,255,0.08))',
        borderRadius: 8,
        padding: 16,
      }}
    >
      {/* ── 9:16 Interactive Canvas (Phone Frame) ─────────────────────────── */}
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8 }}>
        <div
          ref={canvasRef}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          style={{
            width: 210,
            height: 373.33, // exact 9:16 aspect ratio (210 × 16 / 9 = 373.33)
            borderRadius: 18,
            boxShadow: '0 0 0 2px rgba(255,255,255,0.22), 0 8px 26px rgba(0,0,0,0.6)',
            position: 'relative',
            overflow: 'hidden',
            cursor: 'default',
            userSelect: 'none',
            background: '#090d16',
          }}
          title={
            enabled
              ? 'Drag logo, top banner, or subtitles to reposition • Scroll mouse wheel or drag corners to zoom logo'
              : 'Watermark is disabled'
          }
        >
          {/* ── Live Framing Layout Visualization ─────────────────────────── */}
          {isFullBleed ? (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background: 'linear-gradient(180deg, #1e293b 0%, #0f172a 100%)',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <div
                style={{
                  padding: '4px 8px',
                  background: 'rgba(16,185,129,0.25)',
                  border: '1px solid rgba(16,185,129,0.6)',
                  borderRadius: 4,
                  color: '#34d399',
                  fontSize: 10,
                  fontWeight: 800,
                  letterSpacing: 0.3,
                }}
              >
                9:16 Full Bleed Video
              </div>
              <span style={{ fontSize: 8, color: 'rgba(255,255,255,0.6)', marginTop: 4 }}>
                Full Canvas (Zoom & Crop)
              </span>
            </div>
          ) : isCustomTemplate ? (
            <>
              {templateThumbnail ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={templateThumbnail}
                  alt="Template Background"
                  style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    opacity: 0.85,
                  }}
                />
              ) : (
                <div
                  style={{
                    position: 'absolute',
                    inset: 0,
                    backgroundImage:
                      'repeating-linear-gradient(45deg, rgba(99,102,241,0.12) 0, rgba(99,102,241,0.12) 6px, transparent 6px, transparent 12px)',
                    background: '#0c0f18',
                  }}
                />
              )}
              {/* Scaled cutout window */}
              <div
                style={{
                  position: 'absolute',
                  left: `${(windowX / 1080) * 100}%`,
                  top: `${(windowY / 1920) * 100}%`,
                  width: `${Math.max(12, (windowW / 1080) * 100)}%`,
                  height: `${Math.max(10, (windowH / 1920) * 100)}%`,
                  background: 'linear-gradient(135deg, rgba(79,70,229,0.7) 0%, rgba(6,182,212,0.7) 100%)',
                  border: '1.5px solid #38bdf8',
                  borderRadius: 4,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  zIndex: 2,
                  boxShadow: '0 2px 10px rgba(0,0,0,0.6)',
                }}
              >
                <span style={{ fontSize: 9, fontWeight: 800, color: '#fff', textShadow: '0 1px 2px #000' }}>
                  Episode Window
                </span>
                <span style={{ fontSize: 7, color: 'rgba(255,255,255,0.9)' }}>
                  {windowW}×{windowH}
                </span>
              </div>
            </>
          ) : isPresentation ? (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background: 'radial-gradient(circle, #312e81 0%, #0f172a 100%)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <div
                style={{
                  width: '94%',
                  height: '31%',
                  background: 'linear-gradient(135deg, #3b82f6 0%, #8b5cf6 100%)',
                  borderRadius: 8,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  border: '1.5px solid rgba(255,255,255,0.4)',
                  boxShadow: '0 4px 12px rgba(0,0,0,0.6)',
                }}
              >
                <span style={{ fontSize: 10, fontWeight: 800, color: '#fff' }}>Inset Card Video</span>
                <span style={{ fontSize: 8, color: 'rgba(255,255,255,0.85)' }}>94% Width</span>
              </div>
            </div>
          ) : isTopBottom ? (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background: 'radial-gradient(circle, #312e81 0%, #0f172a 100%)',
              }}
            >
              <div
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  right: 0,
                  height: '38%',
                  background: 'linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  borderBottom: '1.5px solid rgba(255,255,255,0.3)',
                }}
              >
                <span style={{ fontSize: 10, fontWeight: 800, color: '#fff' }}>Top Pinned Video</span>
                <span style={{ fontSize: 8, color: 'rgba(255,255,255,0.85)' }}>Captions Below</span>
              </div>
            </div>
          ) : isSmart ? (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background: 'radial-gradient(circle, #312e81 0%, #0f172a 100%)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <div
                style={{
                  width: '100%',
                  height: '32%',
                  background: 'linear-gradient(135deg, #ec4899 0%, #8b5cf6 100%)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  borderTop: '1.5px solid rgba(255,255,255,0.3)',
                  borderBottom: '1.5px solid rgba(255,255,255,0.3)',
                }}
              >
                <span style={{ fontSize: 10, fontWeight: 800, color: '#fff' }}>AI Subject Tracked</span>
                <span style={{ fontSize: 8, color: 'rgba(255,255,255,0.85)' }}>Dynamic Reframe</span>
              </div>
            </div>
          ) : (
            /* Centered Blur (Default) */
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background: 'radial-gradient(circle, #312e81 0%, #0f172a 100%)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <div
                style={{
                  position: 'absolute',
                  inset: 0,
                  backgroundImage:
                    'repeating-linear-gradient(45deg, rgba(255,255,255,0.04) 0, rgba(255,255,255,0.04) 4px, transparent 4px, transparent 8px)',
                  opacity: 0.6,
                }}
              />
              <div
                style={{
                  position: 'relative',
                  width: '100%',
                  height: '31.6%', // exact 16:9 vertical proportion (608/1920 = 31.6%)
                  background: 'linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  borderTop: '1.5px solid rgba(255,255,255,0.35)',
                  borderBottom: '1.5px solid rgba(255,255,255,0.35)',
                  boxShadow: '0 4px 12px rgba(0,0,0,0.5)',
                  zIndex: 1,
                }}
              >
                <span style={{ fontSize: 10, fontWeight: 800, color: '#ffffff', textShadow: '0 1px 2px #000' }}>
                  16:9 Main Video
                </span>
                <span style={{ fontSize: 7.5, color: 'rgba(255,255,255,0.9)' }}>
                  Fit in Center (Blurred Fill)
                </span>
              </div>
            </div>
          )}

          {/* ── Draggable Dynamic Karaoke Subtitles Block ───────────────────── */}
          <div
            onPointerDown={handleCaptionPointerDown}
            onClick={(e) => e.stopPropagation()}
            style={{
              position: 'absolute',
              top: `${(activeCaptionY / 1920) * 100}%`,
              left: '8%',
              right: '8%',
              zIndex: 18,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              cursor: onCaptionYChange ? (isDraggingCaption ? 'grabbing' : 'grab') : 'default',
              userSelect: 'none',
              touchAction: 'none',
            }}
            title={onCaptionYChange ? 'Click and drag vertically to reposition Subtitles' : undefined}
          >
            <div
              style={{
                background: 'rgba(0, 0, 0, 0.75)',
                padding: '4px 10px',
                borderRadius: 5,
                border: isDraggingCaption
                  ? '1.5px dashed #4ade80'
                  : '1px solid rgba(255, 255, 255, 0.25)',
                boxShadow: isDraggingCaption
                  ? '0 0 10px rgba(74, 222, 128, 0.5)'
                  : '0 2px 8px rgba(0,0,0,0.6)',
                textAlign: 'center',
                maxWidth: '100%',
              }}
            >
              <div
                style={{
                  fontSize: 9.5,
                  fontWeight: 900,
                  textTransform: 'uppercase',
                  letterSpacing: 0.3,
                  lineHeight: 1.25,
                  textShadow: '0 2px 4px #000, 0 0 2px #000',
                }}
              >
                <span style={{ color: '#FFFFFF' }}>TALKING ABOUT </span>
                <span style={{ color: '#FFE600', textShadow: '0 0 6px rgba(255,230,0,0.7)' }}>
                  EVERYTHING
                </span>
                <span style={{ color: '#FFFFFF' }}> HERE</span>
              </div>
              {onCaptionYChange && (
                <div
                  style={{
                    fontSize: 7,
                    color: isDraggingCaption ? '#4ade80' : 'rgba(255,255,255,0.4)',
                    marginTop: 2,
                    fontWeight: 700,
                  }}
                >
                  {isDraggingCaption ? `Y: ${activeCaptionY}px` : 'DRAG TO REPOSITION'}
                </div>
              )}
            </div>
          </div>

          {/* ── Top Header / Safe Zone Guide ────────────────────────────────── */}
          <div
            style={{
              position: 'absolute',
              top: 0,
              left: 0,
              right: 0,
              height: `${(144 / 1920) * 100}%`,
              background: 'rgba(0, 0, 0, 0.35)',
              borderBottom: '1px dashed rgba(255,255,255,0.15)',
              pointerEvents: 'none',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              zIndex: 7,
            }}
          >
            <div
              style={{
                width: 44,
                height: 4,
                borderRadius: 2,
                background: 'rgba(255,255,255,0.3)',
              }}
            />
          </div>

          {/* ── Draggable Top Hook Headline Banner Preview ───────────────────────── */}
          {hookHeadline ? (
            <div
              onPointerDown={handleHookPointerDown}
              onClick={(e) => e.stopPropagation()}
              style={{
                position: 'absolute',
                top: `${(activeHookY / 1920) * 100}%`,
                left: `${(activeHookX / 1080) * 100}%`,
                transform: 'translateX(-50%)',
                maxWidth: '88%',
                width: 'max-content',
                zIndex: 19,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                textAlign: 'center',
                cursor: (onHookPosChange || onHookYChange) ? (isDraggingHook ? 'grabbing' : 'grab') : 'default',
                userSelect: 'none',
                touchAction: 'none',
              }}
              title={(onHookPosChange || onHookYChange) ? 'Click and drag anywhere to reposition Hook Banner' : undefined}
            >
              <div
                style={{
                  background: 'rgba(0, 0, 0, 0.85)',
                  padding: '3px 8px',
                  borderRadius: 4,
                  border: isDraggingHook
                    ? '1.5px dashed #FFE600'
                    : '1px solid rgba(253, 224, 71, 0.6)',
                  boxShadow: isDraggingHook
                    ? '0 0 10px rgba(253, 224, 71, 0.5)'
                    : '0 2px 8px rgba(0,0,0,0.6)',
                  maxWidth: '100%',
                }}
              >
                <span
                  style={{
                    fontSize: 8.5,
                    fontWeight: 900,
                    color: '#FFE600',
                    textTransform: 'uppercase',
                    letterSpacing: 0.2,
                    lineHeight: 1.15,
                    display: 'block',
                    textShadow: '0 1px 2px #000',
                    wordBreak: 'break-word',
                  }}
                >
                  {hookHeadline}
                </span>
                {(onHookPosChange || onHookYChange) && (
                  <div
                    style={{
                      fontSize: 6.5,
                      color: isDraggingHook ? '#FFE600' : 'rgba(255,230,0,0.4)',
                      marginTop: 1,
                      fontWeight: 700,
                    }}
                  >
                    {isDraggingHook ? `X: ${activeHookX}px • Y: ${activeHookY}px` : 'DRAG TO REPOSITION'}
                  </div>
                )}
              </div>
            </div>
          ) : null}

          {/* ── Live Series / Episode Badge Preview (Independently Draggable) ────── */}
          {seriesBadge ? (
            <div
              onPointerDown={handleBadgePointerDown}
              onClick={(e) => e.stopPropagation()}
              style={{
                position: 'absolute',
                top: `${(activeBadgeY / 1920) * 100}%`,
                left: `${(activeBadgeX / 1080) * 100}%`,
                zIndex: 21,
                background: 'rgba(0, 0, 0, 0.88)',
                padding: '3px 8px',
                borderRadius: 4,
                border: isDraggingBadge
                  ? '1.5px dashed #38bdf8'
                  : '1px solid rgba(255, 255, 255, 0.75)',
                boxShadow: isDraggingBadge
                  ? '0 0 10px rgba(56, 189, 248, 0.6)'
                  : '0 2px 8px rgba(0,0,0,0.6)',
                cursor: onSeriesBadgePosChange ? (isDraggingBadge ? 'grabbing' : 'grab') : 'default',
                userSelect: 'none',
                touchAction: 'none',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
              }}
              title={onSeriesBadgePosChange ? 'Click and drag anywhere to freely reposition Episode/Part Badge' : undefined}
            >
              <span style={{ fontSize: 7.5, fontWeight: 800, color: '#FFFFFF', textTransform: 'uppercase', letterSpacing: 0.3 }}>
                [{seriesBadge}]
              </span>
              {onSeriesBadgePosChange && (
                <div
                  style={{
                    fontSize: 6,
                    color: isDraggingBadge ? '#38bdf8' : 'rgba(255,255,255,0.45)',
                    marginTop: 1,
                    fontWeight: 700,
                  }}
                >
                  {isDraggingBadge ? `X:${activeBadgeX} Y:${activeBadgeY}` : 'DRAG'}
                </div>
              )}
            </div>
          ) : null}

          {/* ── Bottom YouTube Shorts UI Safe Zone ──────────────────────────── */}
          <div
            style={{
              position: 'absolute',
              bottom: 0,
              left: 0,
              right: 0,
              height: `${(240 / 1920) * 100}%`,
              background: 'linear-gradient(0deg, rgba(0,0,0,0.7) 0%, rgba(0,0,0,0) 100%)',
              pointerEvents: 'none',
              padding: '4px 8px',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'flex-end',
              zIndex: 7,
            }}
          >
            <div style={{ fontSize: 8, color: 'rgba(255,255,255,0.4)', fontWeight: 600 }}>
              Shorts Title & Sound Bar
            </div>
          </div>

          {/* ── Right YouTube Engagement Buttons Mockup ─────────────────────── */}
          <div
            style={{
              position: 'absolute',
              right: 6,
              bottom: 45,
              display: 'flex',
              flexDirection: 'column',
              gap: 7,
              alignItems: 'center',
              pointerEvents: 'none',
              opacity: 0.35,
              zIndex: 7,
            }}
          >
            <div style={{ width: 12, height: 12, borderRadius: '50%', background: '#fff' }} />
            <div style={{ width: 12, height: 12, borderRadius: '50%', background: '#fff' }} />
            <div style={{ width: 12, height: 12, borderRadius: '50%', background: '#fff' }} />
            <div style={{ width: 12, height: 12, borderRadius: '50%', background: '#fff' }} />
          </div>

          {/* ── The Draggable & Resizable Logo Watermark Element ───────────── */}
          {enabled ? (
            <div
              onPointerDown={handleLogoPointerDown}
              onClick={(e) => e.stopPropagation()}
              onWheel={handleWheelZoom}
              style={{
                position: 'absolute',
                left: `${leftPct}%`,
                top: `${topPct}%`,
                width: `${widthPct}%`,
                height: `${heightPct}%`,
                opacity: opacity,
                cursor: isDragging ? 'grabbing' : activeResizeCorner ? 'nwse-resize' : 'grab',
                zIndex: 20,
                transform: isDragging ? 'scale(1.03)' : 'none',
                transition: isDragging || activeResizeCorner ? 'none' : 'box-shadow 0.15s ease',
                touchAction: 'none',
              }}
            >
              <div
                style={{
                  position: 'relative',
                  width: '100%',
                  height: '100%',
                  borderRadius: 4,
                  border:
                    isDragging || activeResizeCorner
                      ? '2px solid #6366f1'
                      : '1.5px solid rgba(255,255,255,0.85)',
                  boxShadow:
                    isDragging || activeResizeCorner
                      ? '0 0 14px rgba(99,102,241,0.9)'
                      : '0 2px 10px rgba(0,0,0,0.6)',
                  background: 'rgba(0,0,0,0.45)',
                  backdropFilter: 'blur(2px)',
                  padding: 2,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  boxSizing: 'border-box',
                }}
              >
                {resolvedLogoUrl ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={resolvedLogoUrl}
                    alt="Channel Watermark"
                    onLoad={handleImageLoad}
                    onError={() => setImageError(true)}
                    style={{
                      width: '100%',
                      height: '100%',
                      objectFit: 'contain',
                      display: 'block',
                      pointerEvents: 'none',
                    }}
                  />
                ) : (
                  <div
                    style={{
                      width: '100%',
                      height: '100%',
                      padding: '2px 4px',
                      fontSize: Math.max(8, Math.round((w / 140) * 11)),
                      fontWeight: 800,
                      color: '#fff',
                      textAlign: 'center',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      textShadow: '0 1px 3px rgba(0,0,0,0.8)',
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      boxSizing: 'border-box',
                    }}
                  >
                    {channelName}
                  </div>
                )}

                {/* ── Active Corner Drag Handles (Interactive Proportional Zoom) ── */}
                {/* Bottom-Right Handle (SE) */}
                <div
                  onPointerDown={(e) => handleCornerPointerDown(e, 'se')}
                  style={{
                    position: 'absolute',
                    right: -5,
                    bottom: -5,
                    width: 10,
                    height: 10,
                    borderRadius: '50%',
                    background: '#6366f1',
                    border: '1.5px solid #ffffff',
                    cursor: 'nwse-resize',
                    zIndex: 25,
                    boxShadow: '0 0 4px rgba(0,0,0,0.8)',
                  }}
                  title="Drag corner to Zoom In / Zoom Out logo"
                />

                {/* Bottom-Left Handle (SW) */}
                <div
                  onPointerDown={(e) => handleCornerPointerDown(e, 'sw')}
                  style={{
                    position: 'absolute',
                    left: -5,
                    bottom: -5,
                    width: 10,
                    height: 10,
                    borderRadius: '50%',
                    background: '#6366f1',
                    border: '1.5px solid #ffffff',
                    cursor: 'nesw-resize',
                    zIndex: 25,
                    boxShadow: '0 0 4px rgba(0,0,0,0.8)',
                  }}
                  title="Drag corner to Zoom In / Zoom Out logo"
                />

                {/* Top-Right Handle (NE) */}
                <div
                  onPointerDown={(e) => handleCornerPointerDown(e, 'ne')}
                  style={{
                    position: 'absolute',
                    right: -5,
                    top: -5,
                    width: 10,
                    height: 10,
                    borderRadius: '50%',
                    background: '#6366f1',
                    border: '1.5px solid #ffffff',
                    cursor: 'nesw-resize',
                    zIndex: 25,
                    boxShadow: '0 0 4px rgba(0,0,0,0.8)',
                  }}
                  title="Drag corner to Zoom In / Zoom Out logo"
                />

                {/* Top-Left Handle (NW) */}
                <div
                  onPointerDown={(e) => handleCornerPointerDown(e, 'nw')}
                  style={{
                    position: 'absolute',
                    left: -5,
                    top: -5,
                    width: 10,
                    height: 10,
                    borderRadius: '50%',
                    background: '#6366f1',
                    border: '1.5px solid #ffffff',
                    cursor: 'nwse-resize',
                    zIndex: 25,
                    boxShadow: '0 0 4px rgba(0,0,0,0.8)',
                  }}
                  title="Drag corner to Zoom In / Zoom Out logo"
                />

                {/* Drag / Zoom badge helper */}
                <div
                  style={{
                    position: 'absolute',
                    top: -15,
                    left: '50%',
                    transform: 'translateX(-50%)',
                    background:
                      isDragging || activeResizeCorner ? '#6366f1' : 'rgba(0,0,0,0.85)',
                    color: '#fff',
                    fontSize: 7,
                    fontWeight: 700,
                    padding: '1px 5px',
                    borderRadius: 3,
                    whiteSpace: 'nowrap',
                    pointerEvents: 'none',
                    letterSpacing: 0.3,
                  }}
                >
                  {isDragging
                    ? 'DRAGGING'
                    : activeResizeCorner
                    ? 'RESIZING'
                    : 'DRAG • SCROLL WHEEL TO ZOOM'}
                </div>
              </div>
            </div>
          ) : (
            /* Watermark Disabled Notice */
            <div
              style={{
                position: 'absolute',
                top: 14,
                left: 12,
                zIndex: 20,
              }}
            >
              {onToggleEnabled && (
                <button
                  type="button"
                  onClick={() => onToggleEnabled(true)}
                  style={{
                    padding: '4px 8px',
                    fontSize: 10,
                    fontWeight: 600,
                    borderRadius: 4,
                    background: 'rgba(0,0,0,0.75)',
                    color: '#e2e8f0',
                    border: '1px dashed rgba(255,255,255,0.4)',
                    cursor: 'pointer',
                  }}
                >
                  + Add Logo Watermark
                </button>
              )}
            </div>
          )}
        </div>

        <span style={{ fontSize: 11, color: 'var(--muted, #888)', fontWeight: 600 }}>
          Interactive 9:16 Canvas
        </span>
      </div>

      {/* ── Control Panel, Zoom Buttons & Presets ─────────────────────────── */}
      <div style={{ flex: 1, minWidth: 260, display: 'flex', flexDirection: 'column', gap: 14 }}>
        {/* Watermark toggle switch if controllable from positioner */}
        {onToggleEnabled && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '8px 12px',
              background: 'var(--surface-2, rgba(255,255,255,0.03))',
              borderRadius: 6,
              border: enabled ? '1px solid var(--accent, #6366f1)' : '1px solid var(--border)',
            }}
          >
            <label
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                cursor: 'pointer',
                margin: 0,
                fontWeight: 600,
                fontSize: 12.5,
              }}
            >
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => onToggleEnabled(e.target.checked)}
              />
              <span>Burn Channel Watermark ({channelName})</span>
            </label>
            <span
              style={{
                fontSize: 10,
                padding: '2px 6px',
                borderRadius: 4,
                background: enabled ? 'rgba(34, 197, 94, 0.15)' : 'rgba(148, 163, 184, 0.1)',
                color: enabled ? '#22c55e' : 'var(--muted)',
                fontWeight: 600,
              }}
            >
              {enabled ? 'Active' : 'Disabled'}
            </span>
          </div>
        )}

        {/* Quick Placement Presets */}
        <div>
          <div
            style={{
              fontSize: 11,
              fontWeight: 700,
              textTransform: 'uppercase',
              letterSpacing: 0.5,
              color: 'var(--muted)',
              marginBottom: 6,
            }}
          >
            Quick Placement Presets
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {PRESETS.map((p) => {
              const active = Math.abs(x - p.x) < 30 && Math.abs(y - p.y) < 30;
              return (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => onChange({ x: p.x, y: p.y, w, opacity })}
                  disabled={!enabled}
                  style={{
                    padding: '5px 10px',
                    fontSize: 11.5,
                    fontWeight: 600,
                    borderRadius: 4,
                    border: active
                      ? '1px solid var(--accent, #6366f1)'
                      : '1px solid var(--border, rgba(255,255,255,0.1))',
                    background: active
                      ? 'rgba(99, 102, 241, 0.15)'
                      : 'var(--surface-2, rgba(255,255,255,0.04))',
                    color: active ? 'var(--accent, #6366f1)' : 'inherit',
                    cursor: enabled ? 'pointer' : 'not-allowed',
                    transition: 'all 0.15s ease',
                    opacity: enabled ? 1 : 0.5,
                  }}
                >
                  📍 {p.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* ── Logo Zoom Controls (Zoom In & Zoom Out) ─────────────────────── */}
        <div
          style={{
            padding: '10px 12px',
            background: 'var(--surface-2, rgba(255,255,255,0.03))',
            borderRadius: 6,
            border: '1px solid var(--border, rgba(255,255,255,0.08))',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 8,
            }}
          >
            <span
              style={{
                fontSize: 11,
                fontWeight: 700,
                textTransform: 'uppercase',
                color: 'var(--muted)',
                letterSpacing: 0.5,
              }}
            >
              Logo Zoom & Scale
            </span>
            <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: '#38bdf8' }}>
              {w}px × {refH}px ({Math.round((w / 140) * 100)}%)
            </span>
          </div>

          {/* Zoom Buttons & Size Presets */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
            <button
              type="button"
              onClick={handleZoomOut}
              disabled={!enabled || w <= 50}
              style={{
                padding: '5px 10px',
                fontSize: 12,
                fontWeight: 600,
                borderRadius: 4,
                border: '1px solid var(--border, rgba(255,255,255,0.15))',
                background: 'rgba(255,255,255,0.05)',
                color: 'inherit',
                cursor: enabled && w > 50 ? 'pointer' : 'not-allowed',
                display: 'flex',
                alignItems: 'center',
                gap: 4,
              }}
              title="Zoom out logo (scale down width and height)"
            >
              🔍− Zoom Out
            </button>

            <button
              type="button"
              onClick={handleZoomIn}
              disabled={!enabled || w >= 450}
              style={{
                padding: '5px 10px',
                fontSize: 12,
                fontWeight: 600,
                borderRadius: 4,
                border: '1px solid var(--border, rgba(255,255,255,0.15))',
                background: 'rgba(255,255,255,0.05)',
                color: 'inherit',
                cursor: enabled && w < 450 ? 'pointer' : 'not-allowed',
                display: 'flex',
                alignItems: 'center',
                gap: 4,
              }}
              title="Zoom in logo (scale up width and height)"
            >
              🔍+ Zoom In
            </button>

            {/* Quick Size Chips */}
            {SIZE_PRESETS.map((sp) => (
              <button
                key={sp.label}
                type="button"
                disabled={!enabled}
                onClick={() => {
                  const targetW = Math.min(sp.w, 1080 - x);
                  const targetH = Math.round(targetW / effectiveAspect);
                  const clampedY = Math.min(y, 1920 - targetH);
                  onChange({ x, y: clampedY, w: targetW, opacity });
                }}
                style={{
                  padding: '4px 7px',
                  fontSize: 11,
                  borderRadius: 4,
                  border:
                    w === sp.w
                      ? '1px solid var(--accent, #6366f1)'
                      : '1px solid var(--border, rgba(255,255,255,0.1))',
                  background:
                    w === sp.w ? 'rgba(99, 102, 241, 0.2)' : 'transparent',
                  color: w === sp.w ? 'var(--accent, #6366f1)' : 'var(--muted)',
                  cursor: enabled ? 'pointer' : 'not-allowed',
                }}
              >
                {sp.label}
              </button>
            ))}
          </div>

          <div className="hint" style={{ fontSize: 10.5, color: 'var(--muted)', margin: 0 }}>
            Both Width ({w}px) and Height ({refH}px) scale proportionally when zooming in, zooming out, scrolling mouse wheel, or dragging corner handles.
          </div>
        </div>

        {/* Live Coordinates readout & sliders */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <div>
              <label style={{ fontSize: 11, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                X Position: <strong className="mono">{x}px</strong>
              </label>
              <input
                type="range"
                min={0}
                max={Math.max(0, 1080 - w)}
                step={5}
                value={x}
                disabled={!enabled}
                onChange={(e) => onChange({ x: Number(e.target.value), y, w, opacity })}
                style={{ width: '100%', accentColor: 'var(--accent, #6366f1)' }}
              />
            </div>
            <div>
              <label style={{ fontSize: 11, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                Y Position: <strong className="mono">{y}px</strong>
              </label>
              <input
                type="range"
                min={0}
                max={Math.max(0, 1920 - refH)}
                step={5}
                value={y}
                disabled={!enabled}
                onChange={(e) => onChange({ x, y: Number(e.target.value), w, opacity })}
                style={{ width: '100%', accentColor: 'var(--accent, #6366f1)' }}
              />
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <div>
              <label style={{ fontSize: 11, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                Size: <strong className="mono">{w}px (W) × {refH}px (H)</strong>
              </label>
              <input
                type="range"
                min={50}
                max={450}
                step={5}
                value={w}
                disabled={!enabled}
                onChange={(e) => {
                  const val = Number(e.target.value);
                  const validX = Math.min(x, 1080 - val);
                  const computedH = Math.round(val / effectiveAspect);
                  const validY = Math.min(y, 1920 - computedH);
                  onChange({ x: validX, y: validY, w: val, opacity });
                }}
                style={{ width: '100%', accentColor: 'var(--accent, #6366f1)' }}
              />
            </div>
            <div>
              <label style={{ fontSize: 11, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                Opacity: <strong className="mono">{Math.round(opacity * 100)}%</strong>
              </label>
              <input
                type="range"
                min={0.1}
                max={1.0}
                step={0.05}
                value={opacity}
                disabled={!enabled}
                onChange={(e) => onChange({ x, y, w, opacity: Number(e.target.value) })}
                style={{ width: '100%', accentColor: 'var(--accent, #6366f1)' }}
              />
            </div>
          </div>
        </div>

        {/* ── Hook Banner, Series Badge & Subtitles Position Controls ──── */}
        {(onHookPosChange || onHookYChange || onSeriesBadgePosChange || onCaptionYChange) && (
          <div
            style={{
              padding: '10px 12px',
              background: 'var(--surface-2, rgba(255,255,255,0.03))',
              borderRadius: 6,
              border: '1px solid var(--border, rgba(255,255,255,0.08))',
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div
              style={{
                fontSize: 11,
                fontWeight: 700,
                textTransform: 'uppercase',
                color: 'var(--muted)',
                letterSpacing: 0.5,
              }}
            >
              Overlay Elements Free Placement
            </div>

            {/* Hook Headline Banner Position */}
            {(onHookPosChange || onHookYChange) && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <label style={{ fontSize: 11, color: 'var(--muted)' }}>
                    🎯 Top Hook Banner: <strong className="mono" style={{ color: '#FFE600' }}>X: {activeHookX}px • Y: {activeHookY}px</strong>
                  </label>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      onClick={() => {
                        if (onHookPosChange) onHookPosChange(540, 154);
                        else if (onHookYChange) onHookYChange(154);
                      }}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeHookY === 154 && activeHookX === 540 ? '1px solid #FFE600' : '1px solid var(--border)',
                        background: activeHookY === 154 && activeHookX === 540 ? 'rgba(255,230,0,0.15)' : 'transparent',
                        color: activeHookY === 154 && activeHookX === 540 ? '#FFE600' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Top-Center (154px)
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        if (onHookPosChange) onHookPosChange(540, 260);
                        else if (onHookYChange) onHookYChange(260);
                      }}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeHookY === 260 ? '1px solid #FFE600' : '1px solid var(--border)',
                        background: activeHookY === 260 ? 'rgba(255,230,0,0.15)' : 'transparent',
                        color: activeHookY === 260 ? '#FFE600' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Mid-Top (260px)
                    </button>
                  </div>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                  <div>
                    <span style={{ fontSize: 9.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                      Horizontal X: <span className="mono">{activeHookX}px</span>
                    </span>
                    <input
                      type="range"
                      min={60}
                      max={1020}
                      step={5}
                      value={activeHookX}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        if (onHookPosChange) onHookPosChange(val, activeHookY);
                      }}
                      disabled={!onHookPosChange}
                      style={{ width: '100%', accentColor: '#FFE600' }}
                    />
                  </div>
                  <div>
                    <span style={{ fontSize: 9.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                      Vertical Y: <span className="mono">{activeHookY}px</span>
                    </span>
                    <input
                      type="range"
                      min={40}
                      max={1850}
                      step={5}
                      value={activeHookY}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        if (onHookPosChange) onHookPosChange(activeHookX, val);
                        else if (onHookYChange) onHookYChange(val);
                      }}
                      style={{ width: '100%', accentColor: '#FFE600' }}
                    />
                  </div>
                </div>
              </div>
            )}

            {/* Series / Episode Badge Position (Independently movable) */}
            {seriesBadge && onSeriesBadgePosChange && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 4, borderTop: '1px dashed var(--border, rgba(255,255,255,0.08))' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <label style={{ fontSize: 11, color: 'var(--muted)' }}>
                    🏷️ Series Badge [{seriesBadge}]: <strong className="mono" style={{ color: '#38bdf8' }}>X: {activeBadgeX}px • Y: {activeBadgeY}px</strong>
                  </label>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      onClick={() => onSeriesBadgePosChange(65, 154)}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeBadgeX === 65 && activeBadgeY === 154 ? '1px solid #38bdf8' : '1px solid var(--border)',
                        background: activeBadgeX === 65 && activeBadgeY === 154 ? 'rgba(56,189,248,0.15)' : 'transparent',
                        color: activeBadgeX === 65 && activeBadgeY === 154 ? '#38bdf8' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Top-Left (65, 154)
                    </button>
                    <button
                      type="button"
                      onClick={() => onSeriesBadgePosChange(880, 154)}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeBadgeX === 880 && activeBadgeY === 154 ? '1px solid #38bdf8' : '1px solid var(--border)',
                        background: activeBadgeX === 880 && activeBadgeY === 154 ? 'rgba(56,189,248,0.15)' : 'transparent',
                        color: activeBadgeX === 880 && activeBadgeY === 154 ? '#38bdf8' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Top-Right
                    </button>
                  </div>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                  <div>
                    <span style={{ fontSize: 9.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                      Horizontal X: <span className="mono">{activeBadgeX}px</span>
                    </span>
                    <input
                      type="range"
                      min={20}
                      max={1000}
                      step={5}
                      value={activeBadgeX}
                      onChange={(e) => onSeriesBadgePosChange(Number(e.target.value), activeBadgeY)}
                      style={{ width: '100%', accentColor: '#38bdf8' }}
                    />
                  </div>
                  <div>
                    <span style={{ fontSize: 9.5, color: 'var(--muted)', display: 'block', marginBottom: 2 }}>
                      Vertical Y: <span className="mono">{activeBadgeY}px</span>
                    </span>
                    <input
                      type="range"
                      min={40}
                      max={1850}
                      step={5}
                      value={activeBadgeY}
                      onChange={(e) => onSeriesBadgePosChange(activeBadgeX, Number(e.target.value))}
                      style={{ width: '100%', accentColor: '#38bdf8' }}
                    />
                  </div>
                </div>
              </div>
            )}

            {onCaptionYChange && (
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <label style={{ fontSize: 11, color: 'var(--muted)' }}>
                    💬 Dynamic Karaoke Subtitles Y: <strong className="mono" style={{ color: '#4ade80' }}>{activeCaptionY}px</strong>
                  </label>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      type="button"
                      onClick={() => onCaptionYChange(1320)}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeCaptionY === 1320 ? '1px solid #4ade80' : '1px solid var(--border)',
                        background: activeCaptionY === 1320 ? 'rgba(74,222,128,0.15)' : 'transparent',
                        color: activeCaptionY === 1320 ? '#4ade80' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Lower-Third (1320px)
                    </button>
                    <button
                      type="button"
                      onClick={() => onCaptionYChange(1420)}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeCaptionY === 1420 ? '1px solid #4ade80' : '1px solid var(--border)',
                        background: activeCaptionY === 1420 ? 'rgba(74,222,128,0.15)' : 'transparent',
                        color: activeCaptionY === 1420 ? '#4ade80' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Standard (1420px)
                    </button>
                    <button
                      type="button"
                      onClick={() => onCaptionYChange(1560)}
                      style={{
                        padding: '2px 6px',
                        fontSize: 10,
                        borderRadius: 3,
                        border: activeCaptionY === 1560 ? '1px solid #4ade80' : '1px solid var(--border)',
                        background: activeCaptionY === 1560 ? 'rgba(74,222,128,0.15)' : 'transparent',
                        color: activeCaptionY === 1560 ? '#4ade80' : 'var(--muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Low (1560px)
                    </button>
                  </div>
                </div>
                <input
                  type="range"
                  min={800}
                  max={1750}
                  step={5}
                  value={activeCaptionY}
                  onChange={(e) => onCaptionYChange(Number(e.target.value))}
                  style={{ width: '100%', accentColor: '#4ade80' }}
                />
              </div>
            )}
          </div>
        )}

        {/* Footer actions */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            marginTop: 4,
            flexWrap: 'wrap',
            gap: 8,
          }}
        >
          <button
            type="button"
            onClick={() => onChange({ x: 12, y: 663, w: 140, opacity })}
            disabled={!enabled}
            style={{
              fontSize: 11,
              background: 'none',
              border: 'none',
              color: 'var(--muted, #888)',
              textDecoration: 'underline',
              cursor: enabled ? 'pointer' : 'not-allowed',
              padding: 0,
            }}
          >
            Reset to Channel Default (x=12, y=663, w=140)
          </button>

          {onSaveDefault && (
            <button
              type="button"
              onClick={onSaveDefault}
              disabled={savingDefault || !enabled}
              style={{
                fontSize: 12,
                fontWeight: 600,
                padding: '6px 12px',
                borderRadius: 4,
                background: saveSuccess ? 'rgba(34,197,94,0.2)' : 'var(--accent, #6366f1)',
                color: saveSuccess ? '#22c55e' : '#fff',
                border: saveSuccess ? '1px solid #22c55e' : 'none',
                cursor: savingDefault || !enabled ? 'not-allowed' : 'pointer',
                transition: 'all 0.15s ease',
              }}
            >
              {savingDefault
                ? 'Saving...'
                : saveSuccess
                ? '✓ Saved as Default'
                : 'Save as Channel Default'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
