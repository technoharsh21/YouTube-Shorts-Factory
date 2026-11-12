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
    """Choose frames on either side of the hero frame without touching fades."""
    if duration_s <= 0:
        raise ValueError("duration_s must be > 0")
    edge = min(0.25, duration_s / 4)
    high = max(edge, duration_s - edge)
    offset = max(0.25, min(2.0, duration_s * 0.2))
    before = min(max(primary_s - offset, edge), high)
    after = min(max(primary_s + offset, edge), high)
    if before == after and high > edge:
        before, after = edge, high
    return round(before, 3), round(after, 3)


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
    """Compose a hero frame, two supporting tiles, and outlined title text."""
    if not frame_paths:
        raise ThumbnailError("designed thumbnail requires at least one frame")
    images: list[np.ndarray] = []
    for path in frame_paths[:3]:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ThumbnailError("could not decode a thumbnail source frame")
        images.append(image)
    while len(images) < 3:
        images.append(images[-1].copy())

    hero_h = round(target_height * 0.68)
    tile_h = target_height - hero_h
    split = target_width // 2
    canvas = _cover(images[0], target_width, target_height)
    canvas = cv2.GaussianBlur(canvas, (0, 0), sigmaX=max(3, target_width / 80))
    canvas = cv2.addWeighted(canvas, 0.55, np.zeros_like(canvas), 0.45, 0)
    canvas[:hero_h] = _cover(images[0], target_width, hero_h)
    canvas[hero_h:, :split] = _cover(images[1], split, tile_h)
    canvas[hero_h:, split:] = _cover(images[2], target_width - split, tile_h)

    border = max(2, target_width // 120)
    cv2.line(canvas, (0, hero_h), (target_width, hero_h), (255, 255, 255), border)
    cv2.line(canvas, (split, hero_h), (split, target_height), (255, 255, 255), border)

    if title:
        title_text, emojis = split_title_emojis(title)
        pil_image = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)).convert("RGBA")
        overlay = Image.new("RGBA", pil_image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        margin = max(12, round(target_width * 0.055))
        max_text_width = target_width - 2 * margin
        font_size = max(18, round(target_width * 0.105))
        lines: list[str] = []
        font = _text_font(title_font, font_size)
        while font_size >= 16:
            font = _text_font(title_font, font_size)
            lines = _wrap_title(draw, title_text, font, max_text_width)
            if len(lines) <= 3 and all(
                draw.textbbox((0, 0), line, font=font, stroke_width=1)[2] <= max_text_width
                for line in lines
            ):
                break
            font_size -= 2
        lines = lines[:3]
        sample_box = draw.textbbox((0, 0), "Ag", font=font, stroke_width=1)
        line_h = sample_box[3] - sample_box[1]
        gap = max(4, round(font_size * 0.18))
        block_h = len(lines) * line_h + max(0, len(lines) - 1) * gap
        pad_y = max(10, round(font_size * 0.42))
        card_top = max(margin, min(hero_h - block_h - 2 * pad_y - margin, round(hero_h * 0.58)))
        card_bottom = card_top + block_h + 2 * pad_y
        draw.rounded_rectangle(
            (margin // 2, card_top, target_width - margin // 2, card_bottom),
            radius=max(10, round(target_width * 0.025)),
            fill=(5, 8, 14, 205),
            outline=(255, 212, 42, 225),
            width=max(2, target_width // 180),
        )
        y = card_top + pad_y
        stroke = max(1, font_size // 18)
        for index, line in enumerate(lines):
            color = (255, 212, 42, 255) if index == 0 else (255, 255, 255, 255)
            draw.text(
                (margin, y), line, font=font, fill=color,
                stroke_width=stroke, stroke_fill=(0, 0, 0, 245),
            )
            y += line_h + gap

        emoji_size = max(28, round(target_width * 0.13))
        emoji_strip = _render_emoji_strip(emojis, emoji_size, emoji_font)
        if emoji_strip is not None:
            badge_pad = max(5, emoji_size // 8)
            badge_w = emoji_strip.width + 2 * badge_pad
            badge_h = emoji_size + 2 * badge_pad
            badge_x = int(target_width - margin - badge_w)
            badge_y = int(max(margin, card_top - badge_h // 2))
            draw.rounded_rectangle(
                (badge_x, badge_y, badge_x + badge_w, badge_y + badge_h),
                radius=badge_h // 2,
                fill=(5, 8, 14, 235),
                outline=(255, 255, 255, 220),
                width=max(2, target_width // 180),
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
