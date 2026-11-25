"""Tests for multi-frame thumbnail collage and Hindi/Devanagari title rendering."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from shorts_factory.thumbnails.design import (
    _resolve_title_font_pattern,
    compose_designed_thumbnail,
)


def _write_solid_frame(path: Path, bgr: tuple[int, int, int], *, width: int = 640, height: int = 360) -> Path:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:, :] = bgr
    # Add a distinct pattern so Laplacian sharpness differs when needed
    cv2.rectangle(img, (40, 40), (width - 40, height - 40), (255, 255, 255), 2)
    cv2.imwrite(str(path), img)
    return path


def test_hindi_title_resolves_devanagari_font_and_renders_collage(tmp_path: Path) -> None:
    pattern = _resolve_title_font_pattern("Noto Sans:style=Bold", "असली कहानी यहाँ है")
    assert "Devanagari" in pattern or "FreeSans" in pattern

    f1 = _write_solid_frame(tmp_path / "f1.jpg", (200, 30, 30))   # blue
    f2 = _write_solid_frame(tmp_path / "f2.jpg", (30, 200, 30))   # green
    f3 = _write_solid_frame(tmp_path / "f3.jpg", (30, 30, 200))   # red
    out = tmp_path / "thumb.jpg"

    compose_designed_thumbnail(
        frame_paths=[f1, f2, f3],
        out_path=out,
        target_width=1280,
        target_height=720,
        title="असली कहानी यहाँ है 🔥",
    )
    assert out.is_file()
    rendered = cv2.imread(str(out))
    assert rendered is not None
    assert rendered.shape == (720, 1280, 3)

    # Verify all 3 panels are distinct (not just 1 image duplicated)
    left_pixel = rendered[100, 200]
    top_right_pixel = rendered[100, 1000]
    bottom_right_pixel = rendered[450, 1000]
    assert not np.array_equal(left_pixel, top_right_pixel)
    assert not np.array_equal(top_right_pixel, bottom_right_pixel)


def test_blank_black_frames_are_filtered_out(tmp_path: Path) -> None:
    f_good1 = _write_solid_frame(tmp_path / "g1.jpg", (200, 40, 40))
    f_black = tmp_path / "black.jpg"
    cv2.imwrite(str(f_black), np.zeros((360, 640, 3), dtype=np.uint8))
    f_good2 = _write_solid_frame(tmp_path / "g2.jpg", (40, 200, 40))
    out = tmp_path / "portrait.jpg"

    compose_designed_thumbnail(
        frame_paths=[f_good1, f_black, f_good2],
        out_path=out,
        target_width=1080,
        target_height=1920,
        title="असली कहानी",
    )
    rendered = cv2.imread(str(out))
    assert rendered is not None
    # Neither top nor bottom half should be pure black
    assert float(rendered[300, 540].mean()) > 20.0
    assert float(rendered[1300, 540].mean()) > 20.0
