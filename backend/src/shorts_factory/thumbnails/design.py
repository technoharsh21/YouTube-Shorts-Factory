"""Local, source-backed thumbnail composition.

The compositor deliberately does not synthesize pixels with a generative
model. It combines several frames from the completed Short and renders only
bounded narration text, preserving content accuracy while producing a
designed image rather than a single-frame screenshot.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..narration.model import NarrationScript
from .extract import ThumbnailError

_SPACE_RE = re.compile(r"\s+")


def _is_emoji_base(char: str) -> bool:
    code = ord(char)
    return unicodedata.category(char) == "So" or 0x1F1E6 <= code <= 0x1FAFF


def split_title_emojis(title: str) -> tuple[str, list[str]]:
    """Separate emoji grapheme-like clusters from title copy.

    Handles variation selectors, skin-tone modifiers, flags and common ZWJ
    sequences without adding a Unicode segmentation dependency.
    """
    text: list[str] = []
    emojis: list[str] = []
    index = 0
    while index < len(title):
        char = title[index]
        if not _is_emoji_base(char):
            text.append(char)
            index += 1
            continue
        cluster = char
        index += 1
        if (
            0x1F1E6 <= ord(char) <= 0x1F1FF
            and index < len(title)
            and 0x1F1E6 <= ord(title[index]) <= 0x1F1FF
        ):
            cluster += title[index]
            index += 1
        while index < len(title):
            code = ord(title[index])
            if code in {0xFE0E, 0xFE0F} or 0x1F3FB <= code <= 0x1F3FF:
                cluster += title[index]
                index += 1
                continue
            if code == 0x200D and index + 1 < len(title):
                cluster += title[index:index + 2]
                index += 2
                continue
            break
        emojis.append(cluster)
        text.append(" ")
    return _SPACE_RE.sub(" ", "".join(text)).strip(), emojis


def normalize_title(
    text: str,
    *,
    max_words: int = 6,
    max_chars: int = 48,
) -> str:
    """Normalize and bound trusted editorial or narration title text."""
    normalized = unicodedata.normalize("NFKC", text)
    clean = "".join(
        char for char in normalized
        if not unicodedata.category(char).startswith("C") or char == "\u200d"
    )
    clean = _SPACE_RE.sub(" ", clean).strip(" .,:-")
    if not clean:
        return ""
    selected: list[str] = []
    for word in clean.split():
        candidate = " ".join([*selected, word])
        if len(selected) >= max_words or len(candidate) > max_chars:
            break
        selected.append(word)
    if not selected:
        return clean[:max_chars].strip().upper()
    return " ".join(selected).upper()


def title_from_script(
    script: NarrationScript | None,
    *,
    max_words: int = 6,
    max_chars: int = 48,
) -> str:
    """Return bounded title text from the narration hook."""
    if script is None or script.narration_disabled or not script.segments:
        return ""
    segment = next((item for item in script.segments if item.role == "hook"), script.segments[0])
    return normalize_title(segment.text, max_words=max_words, max_chars=max_chars)


@lru_cache(maxsize=8)
def _font_path(pattern: str) -> Path | None:
    executable = shutil.which("fc-match")
    if executable is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - fixed executable and argv
            [executable, "-f", "%{file}", pattern],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    path = Path(result.stdout.strip())
    return path if path.is_file() else None


def _contains_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097F" for ch in text)


def _resolve_title_font_pattern(pattern: str, text: str) -> str:
    """Use a Devanagari-capable bold font when Hindi/Devanagari script is present."""
    if not _contains_devanagari(text):
        return pattern
    for candidate in ("Noto Sans Devanagari:style=Bold", "FreeSans:style=Bold"):
        if _font_path(candidate) is not None:
            return candidate
    return pattern


def _text_font(pattern: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _font_path(pattern)
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size=size)


def _wrap_title(
    draw: ImageDraw.ImageDraw,
    title: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in title.split():
        candidate = f"{current} {word}".strip()
        width = draw.textbbox((0, 0), candidate, font=font, stroke_width=1)[2]
        if current and width > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _render_emoji_strip(emojis: list[str], size: int, pattern: str) -> Image.Image | None:
    path = _font_path(pattern)
    if path is None or not emojis:
        return None
    try:
        font = ImageFont.truetype(path, 109)
        source = Image.new("RGBA", (136 * min(2, len(emojis)), 136), (0, 0, 0, 0))
        draw = ImageDraw.Draw(source)
        draw.text((0, -9), "".join(emojis[:2]), font=font, embedded_color=True)
    except (OSError, ValueError):
        return None
    box = source.getbbox()
    if box is None:
        return None
    cropped = source.crop(box)
    width = max(1, round(cropped.width * size / cropped.height))
    return cropped.resize((width, size), Image.Resampling.LANCZOS)


def support_timestamps(primary_s: float, duration_s: float) -> tuple[float, float]:
    """Choose two distinct moments across the clip without touching edge fades."""
    if duration_s <= 0:
        raise ValueError("duration_s must be > 0")
    edge = min(0.5, duration_s / 5)
    high = max(edge, duration_s - edge)
    span = max(0.0, high - edge)
    if span < 0.5:
        return round(edge, 3), round(high, 3)
    # Pick two well-separated anchors (early & late in the clip) away from primary_s.
    candidates = [
        edge + span * 0.15,
        edge + span * 0.50,
        edge + span * 0.85,
    ]
    candidates.sort(key=lambda t: abs(t - primary_s), reverse=True)
    first, second = sorted(candidates[:2])
    return round(first, 3), round(second, 3)


def _cover(image: np.ndarray, width: int, height: int) -> np.ndarray:
    src_h, src_w = image.shape[:2]
    scale = max(width / src_w, height / src_h)
    resized = cv2.resize(
        image,
        (max(width, round(src_w * scale)), max(height, round(src_h * scale))),
        interpolation=cv2.INTER_LANCZOS4,
    )
    y = (resized.shape[0] - height) // 2
    x = (resized.shape[1] - width) // 2
    return resized[y:y + height, x:x + width].copy()


def _is_blank_frame(img: np.ndarray) -> bool:
    """Detect near-black or solid blank frames (e.g. fade-outs/transitions)."""
    return float(img.mean()) < 14.0 or float(img.std()) < 8.0


def _pick_sharpest_hero_index(images: list[np.ndarray]) -> int:
    """Return index of the sharpest, highest-detail frame using Laplacian variance."""
    best_idx = 0
    best_score = -1.0
    for idx, img in enumerate(images):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _enhance_hero(img: np.ndarray) -> np.ndarray:
    """Apply subtle YouTube-ready contrast and saturation boost."""
    boosted = cv2.convertScaleAbs(img, alpha=1.10, beta=4)
    hsv = cv2.cvtColor(boosted, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.15, 0, 255)
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)


def compose_designed_thumbnail(
    *,
    frame_paths: list[Path],
    out_path: Path,
    target_width: int,
    target_height: int,
    title: str = "",
    jpeg_quality: int = 2,
    title_font: str = "Noto Sans:style=Bold",
    emoji_font: str = "Noto Color Emoji",
) -> Path:
    """Compose a full-bleed hero frame with gradient vignette and bold curiosity title."""
    if not frame_paths:
        raise ThumbnailError("designed thumbnail requires at least one frame")
    images: list[np.ndarray] = []
    for path in frame_paths[:3]:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ThumbnailError("could not decode a thumbnail source frame")
        images.append(image)

    non_blank = [img for img in images if not _is_blank_frame(img)]
    usable = non_blank if non_blank else images
    enhanced = [_enhance_hero(img) for img in usable]
    hero_idx = _pick_sharpest_hero_index(enhanced)
    hero = enhanced[hero_idx]
    others = [img for idx, img in enumerate(enhanced) if idx != hero_idx]
    hero_h, hero_w = hero.shape[:2]
    border_px = max(2, min(target_width, target_height) // 180)

    if target_height > target_width and len(others) >= 2:
        # 9:16 portrait full-canvas 3-frame collage:
        # Top 52% = hero frame, Bottom 48% = 2 side-by-side supporting frames.
        canvas = np.zeros((target_height, target_width, 3), dtype=np.uint8)
        split_y = round(target_height * 0.52)
        half_w = target_width // 2
        bot_h = target_height - split_y
        canvas[:split_y, :] = _cover(hero, target_width, split_y)
        canvas[split_y:, :half_w] = _cover(others[0], half_w, bot_h)
        canvas[split_y:, half_w:] = _cover(others[1], target_width - half_w, bot_h)
        cv2.line(canvas, (0, split_y), (target_width, split_y), (255, 255, 255), border_px)
        cv2.line(canvas, (half_w, split_y), (half_w, target_height), (255, 255, 255), border_px)
    elif target_height > target_width and len(others) == 1:
        # 9:16 portrait 2-frame split collage
        canvas = np.zeros((target_height, target_width, 3), dtype=np.uint8)
        split_y = round(target_height * 0.54)
        canvas[:split_y, :] = _cover(hero, target_width, split_y)
        canvas[split_y:, :] = _cover(others[0], target_width, target_height - split_y)
        cv2.line(canvas, (0, split_y), (target_width, split_y), (255, 255, 255), border_px)
    elif target_height > target_width and hero_w > hero_h:
        # Single 16:9 frame on 9:16 canvas: blurred backdrop + crisp centered hero
        backdrop = _cover(hero, target_width, target_height)
        backdrop = cv2.GaussianBlur(backdrop, (0, 0), sigmaX=max(10, target_width / 32))
        canvas = cv2.addWeighted(backdrop, 0.45, np.zeros_like(backdrop), 0.55, 0)
        fit_h = max(1, min(target_height, round(target_width * hero_h / hero_w)))
        fitted = cv2.resize(hero, (target_width, fit_h), interpolation=cv2.INTER_AREA)
        y_top = max(0, round((target_height * 0.56 - fit_h) * 0.5))
        canvas[y_top:y_top + fit_h, :] = fitted
        cv2.line(canvas, (0, y_top), (target_width, y_top), (255, 255, 255), border_px)
        cv2.line(canvas, (0, y_top + fit_h), (target_width, y_top + fit_h), (255, 255, 255), border_px)
    elif len(others) >= 2:
        # Landscape / square multi-frame collage: hero on left (62%), 2 supporting frames stacked on right (38%)
        canvas = np.zeros((target_height, target_width, 3), dtype=np.uint8)
        split_x = round(target_width * 0.62)
        split_y = target_height // 2
        right_w = target_width - split_x
        canvas[:, :split_x] = _cover(hero, split_x, target_height)
        canvas[:split_y, split_x:] = _cover(others[0], right_w, split_y)
        canvas[split_y:, split_x:] = _cover(others[1], right_w, target_height - split_y)
        cv2.line(canvas, (split_x, 0), (split_x, target_height), (255, 255, 255), border_px)
        cv2.line(canvas, (split_x, split_y), (target_width, split_y), (255, 255, 255), border_px)
    elif len(others) == 1:
        # 2-frame split collage
        canvas = np.zeros((target_height, target_width, 3), dtype=np.uint8)
        split_x = round(target_width * 0.58)
        canvas[:, :split_x] = _cover(hero, split_x, target_height)
        canvas[:, split_x:] = _cover(others[0], target_width - split_x, target_height)
        cv2.line(canvas, (split_x, 0), (split_x, target_height), (255, 255, 255), border_px)
    else:
        canvas = _cover(hero, target_width, target_height)

    # Smooth dark gradient across the bottom 45% so faces/action in the top
    # 55% stay unobstructed while title text pops with high contrast.
    grad_start = round(target_height * 0.48)
    grad_h = target_height - grad_start
    if grad_h > 0:
        alpha = np.linspace(0.0, 0.86, grad_h, dtype=np.float32)[:, None, None]
        region = canvas[grad_start:, :].astype(np.float32)
        dark = np.zeros_like(region)
        dark[:, :] = (12.0, 8.0, 5.0)  # deep cinematic navy-black in BGR
        canvas[grad_start:, :] = np.clip(region * (1.0 - alpha) + dark * alpha, 0, 255).astype(
            np.uint8
        )

    if title:
        title_text, emojis = split_title_emojis(title)
        pil_image = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)).convert("RGBA")
        overlay = Image.new("RGBA", pil_image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        margin = max(16, round(target_width * 0.055))
        accent_w = max(6, round(target_width * 0.010))
        text_x = margin + accent_w + max(10, round(target_width * 0.015))
        max_text_width = target_width - text_x - margin
        effective_font = _resolve_title_font_pattern(title_font, title_text)
        font_size = max(20, round(target_width * 0.092))
        lines: list[str] = []
        font = _text_font(effective_font, font_size)
        while font_size >= 16:
            font = _text_font(effective_font, font_size)
            lines = _wrap_title(draw, title_text, font, max_text_width)
            if len(lines) <= 2 and all(
                draw.textbbox((0, 0), line, font=font, stroke_width=1)[2] <= max_text_width
                for line in lines
            ):
                break
            font_size -= 2
        lines = lines[:2]
        sample_str = "Agहिन्दी" if _contains_devanagari(title_text) else "Ag"
        sample_box = draw.textbbox((0, 0), sample_str, font=font, stroke_width=1)
        line_h = sample_box[3] - sample_box[1]
        gap = max(6, round(font_size * 0.20))
        block_h = len(lines) * line_h + max(0, len(lines) - 1) * gap
        bottom_margin = (
            max(margin, round(target_height * 0.14))
            if target_height > target_width
            else margin
        )
        block_top = max(margin, target_height - bottom_margin - block_h)

        # Red high-tension accent bar next to the curiosity title
        draw.rounded_rectangle(
            (margin, block_top, margin + accent_w, block_top + block_h),
            radius=accent_w // 2,
            fill=(239, 68, 68, 255),
        )
        y = block_top
        stroke = max(2, font_size // 14)
        for index, line in enumerate(lines):
            color = (255, 230, 0, 255) if index == 0 else (255, 255, 255, 255)
            draw.text(
                (text_x, y), line, font=font, fill=color,
                stroke_width=stroke, stroke_fill=(0, 0, 0, 255),
            )
            y += line_h + gap

        emoji_size = max(28, round(target_width * 0.11))
        emoji_strip = _render_emoji_strip(emojis, emoji_size, emoji_font)
        if emoji_strip is not None:
            badge_pad = max(6, emoji_size // 8)
            badge_w = emoji_strip.width + 2 * badge_pad
            badge_h = emoji_size + 2 * badge_pad
            badge_x = int(target_width - margin - badge_w)
            badge_y = int(margin)
            draw.rounded_rectangle(
                (badge_x, badge_y, badge_x + badge_w, badge_y + badge_h),
                radius=badge_h // 2,
                fill=(10, 12, 18, 215),
                outline=(255, 230, 0, 235),
                width=max(2, target_width // 220),
            )
            overlay.alpha_composite(emoji_strip, (badge_x + badge_pad, badge_y + badge_pad))
        pil_image = Image.alpha_composite(pil_image, overlay).convert("RGB")
        canvas = cv2.cvtColor(np.asarray(pil_image), cv2.COLOR_RGB2BGR)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(f"{out_path.stem}.part.jpg")
    try:
        quality = max(40, min(100, 102 - jpeg_quality * 2))
        if not cv2.imwrite(str(part), canvas, [cv2.IMWRITE_JPEG_QUALITY, quality]):
            raise ThumbnailError("could not encode designed thumbnail")
        part.replace(out_path)
    finally:
        part.unlink(missing_ok=True)
    return out_path
