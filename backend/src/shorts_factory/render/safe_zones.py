"""Vertical safe zones for 9:16 Shorts (Phase 14).

YouTube's player chrome overlays the right rail (like/comment/share), the
bottom-left (title/channel) and a top status area. Content that must
survive — captions, burned-in text, key framing — has to stay inside the
computed safe rectangle. These are the renderer's authoritative bounds;
the subtitle validator uses the same numbers from its own model defaults
(mirrored here so both layers agree).
"""

from __future__ import annotations

from dataclasses import dataclass

from .profile import CaptionProfileRef, RenderProfile, RenderProfileError


@dataclass(frozen=True)
class SafeZones:
    """Pixel bands reserved on a WxH canvas (distances from edges)."""

    width: int
    height: int
    #: Top band: platform status/title UI overlays.
    top_px: int
    #: Bottom band: title/channel/actions overlays — captions sit ABOVE
    #: this band (their MarginV == bottom_px + caption_gap is owned by the
    #: subtitle profile).
    bottom_px: int
    #: Right rail: like/comment/share/actions column.
    right_px: int
    #: Left band (usually small; keep symmetric slack).
    left_px: int = 40

    @property
    def safe_width(self) -> int:
        return self.width - self.left_px - self.right_px

    @property
    def safe_height(self) -> int:
        return self.height - self.top_px - self.bottom_px

    def contains(self, x: int, y: int, w: int, h: int) -> bool:
        """True when a box lies fully inside the safe rectangle."""
        return (self.left_px <= x and self.top_px <= y
                and x + w <= self.width - self.right_px
                and y + h <= self.height - self.bottom_px)

    def validate(self) -> None:
        if self.safe_width <= 0 or self.safe_height <= 0:
            raise RenderProfileError(
                f"safe zones leave no usable area on {self.width}x"
                f"{self.height}: top={self.top_px} bottom={self.bottom_px} "
                f"left={self.left_px} right={self.right_px}")

    def as_dict(self) -> dict[str, int]:
        return {
            "width": self.width, "height": self.height,
            "top": self.top_px, "bottom": self.bottom_px,
            "left": self.left_px, "right": self.right_px,
        }


#: YouTube mobile chrome guidance at 1080x1920. Bottom band matches the
#: subtitle model's default margin_bottom (480) so the caption line clears
#: title/actions; top matches its margin_top default (144).
_YOUTUBE_CHROME_1080x1920 = SafeZones(
    width=1080, height=1920,
    top_px=144, bottom_px=480, right_px=140, left_px=40)


def safe_zones_for(profile: RenderProfile) -> SafeZones:
    """Safe zones scaled to the profile canvas, caption margins honored."""
    cap: CaptionProfileRef = profile.caption_profile
    # Caption margins are authored at 1080x1920; scale them to the canvas
    # so small render canvases keep a usable area.
    cap_top = cap.top_margin_px * profile.height // 1920
    cap_bottom = cap.bottom_margin_px * profile.height // 1920
    zones = SafeZones(
        width=profile.width,
        height=profile.height,
        # Caption top margin may only shrink, never exceed, platform top
        top_px=min(cap_top, _YOUTUBE_CHROME_1080x1920.top_px
                   * profile.height // 1920),
        bottom_px=max(cap_bottom,
                      _YOUTUBE_CHROME_1080x1920.bottom_px
                      * profile.height // 1920),
        right_px=_YOUTUBE_CHROME_1080x1920.right_px * profile.width // 1080,
        left_px=_YOUTUBE_CHROME_1080x1920.left_px * profile.width // 1080,
    )
    zones.validate()
    return zones
