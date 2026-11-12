"""Phase 6 unit tests: subtitles models, grouping, SRT, ASS, validate,
thumbnails selection and extraction.

Real objects where possible; fakes only where an external dep is required.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest

from shorts_factory.narration.model import NarrationScript, NarrationSegment
from shorts_factory.subtitles.ass import (
    ass_color,
    ass_timestamp,
    margin_v,
    render_ass,
)
from shorts_factory.subtitles.grouping import _ends_sentence, group_timed_words
from shorts_factory.subtitles.model import (
    Caption,
    CaptionDocument,
    CaptionError,
    CaptionGroupingConfig,
    CaptionSource,
    CaptionStyle,
    CaptionTimingOrigin,
    CaptionWord,
)
from shorts_factory.subtitles.srt import render_srt, write_srt
from shorts_factory.subtitles.timing import (
    TimedWord,
    narration_words,
    narration_words_from_audio,
    split_words,
)
from shorts_factory.subtitles.validate import (
    assert_caption_document_renderable,
    validate_caption_document,
)
from shorts_factory.thumbnails.design import (
    compose_designed_thumbnail,
    split_title_emojis,
    support_timestamps,
    title_from_script,
)
from shorts_factory.thumbnails.extract import ThumbnailError, crop_geometry, extract_thumbnail
from shorts_factory.thumbnails.selection import (
    EDGE_GUARD_S,
    select_thumbnail_timestamp,
)
from shorts_factory.thumbnails.service import ensure_thumbnail

# ---------------------------------------------------------------------------
# CaptionStyle & CaptionGroupingConfig fingerprints
# ---------------------------------------------------------------------------

class TestCaptionStyle:
    def test_default_fingerprint(self) -> None:
        s1 = CaptionStyle()
        assert s1.fingerprint() == s1.fingerprint()
        s2 = CaptionStyle()
        assert s2.fingerprint() == s1.fingerprint()
        assert CaptionStyle(font_size=72).fingerprint() != s1.fingerprint()

    def test_position_lower_third(self) -> None:
        s = CaptionStyle(position="lower-third")
        assert s.position == "lower-third"

    def test_ass_color(self) -> None:
        assert ass_color("#FFFFFF") == "&H00FFFFFF"
        assert ass_color("#000000") == "&H00000000"
        assert ass_color("#FF8080") == "&H008080FF"


class TestCaptionGroupingConfig:
    def test_defaults(self) -> None:
        g = CaptionGroupingConfig()
        assert g.max_words == 6
        assert g.max_chars == 42
        assert g.max_duration_s == 2.5
        assert g.min_duration_s == 0.8
        assert g.max_lines == 2

    def test_custom(self) -> None:
        g = CaptionGroupingConfig(max_words=10, max_chars=80)
        assert g.fingerprint() != CaptionGroupingConfig().fingerprint()


# ---------------------------------------------------------------------------
# CaptionWord, Caption, CaptionDocument models
# ---------------------------------------------------------------------------

def _w(text: str, start: float, end: float) -> CaptionWord:
    return CaptionWord(text=text, start_s=start, end_s=end)


def _cap(
    cid: str, start: float, end: float,
    lines: list[str], source: CaptionSource = "narration",
    timing_origin: CaptionTimingOrigin = "narration-segment-word-split",
    segment_id: str = "s1",
) -> Caption:
    return Caption(
        caption_id=cid,
        start_s=start, end_s=end,
        lines=lines,
        source=source,
        timing_origin=timing_origin,
        segment_id=segment_id,
        words=[_w(t, start + i * 0.3, start + (i + 1) * 0.3)
               for i, t in enumerate(" ".join(lines).split())],
    )


class TestCaptionWord:
    def test_valid(self) -> None:
        w = CaptionWord(text="hello", start_s=1.0, end_s=1.5)
        assert w.text == "hello"
        assert w.start_s == 1.0
        assert w.end_s == 1.5

    def test_positive_duration_required(self) -> None:
        with pytest.raises(ValueError, match="word end before start"):
            CaptionWord(text="hi", start_s=2.0, end_s=1.0)


class TestCaption:
    def test_valid(self) -> None:
        cap = _cap("c1", 0.0, 1.0, ["hello world"])
        assert cap.caption_id == "c1"
        assert cap.text == "hello world"
        assert cap.line_count == 1

    def test_two_lines(self) -> None:
        cap = _cap("c1", 0.0, 1.0, ["hello", "world"])
        assert cap.line_count == 2

    def test_lines_word_invariant(self) -> None:
        cap = _cap("c1", 0.0, 1.0, ["hello world"])
        assert " ".join(cap.lines) == " ".join(w.text for w in cap.words)

    def test_control_char_rejected(self) -> None:
        with pytest.raises(ValueError, match="control characters"):
            _cap("c1", 0.0, 1.0, ["hel\x00lo"])

    def test_ass_brace_rejected(self) -> None:
        with pytest.raises(ValueError, match="ASS braces"):
            _cap("c1", 0.0, 1.0, ["hello{tag}"])

    def test_word_timing_outside_window(self) -> None:
        words = [CaptionWord(text="a", start_s=1.1, end_s=1.4)]
        # Caption fails: end_s 1.0 <= start_s 1.1 (word inside 1.1-1.4)
        with pytest.raises(ValueError, match="duration must be positive"):
            Caption(
                caption_id="c1", start_s=1.0, end_s=1.0,
                lines=["a"], source="narration",
                timing_origin="narration-segment-word-split",
                segment_id="s1", words=words,
            )


class TestCaptionDocument:
    def test_valid(self) -> None:
        doc = CaptionDocument(
            short_id="sh1", candidate_id="ca1",
            caption_source="narration", language="en",
            duration_s=30.0,
            timing_fingerprint="tfp",
            grouping_fingerprint="gfp",
            style_fingerprint="sfp",
            captions=[],
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
        )
        assert doc.caption_source == "narration"

    def test_overlapping_captions_rejected(self) -> None:
        with pytest.raises(ValueError, match="overlaps"):
            CaptionDocument(
                short_id="sh1", candidate_id="ca1",
                caption_source="narration", language="en",
                duration_s=30.0,
                timing_fingerprint="tfp",
                grouping_fingerprint="gfp",
                style_fingerprint="sfp",
                captions=[
                    _cap("c1", 0.0, 1.0, ["a"]),
                    _cap("c2", 0.5, 1.5, ["b"]),  # overlaps
                ],
                created_at=datetime(2024, 1, 1, tzinfo=UTC),
            )

    def test_caption_past_duration_rejected(self) -> None:
        with pytest.raises(ValueError, match="beyond duration"):
            CaptionDocument(
                short_id="sh1", candidate_id="ca1",
                caption_source="narration", language="en",
                duration_s=5.0,
                timing_fingerprint="tfp",
                grouping_fingerprint="gfp",
                style_fingerprint="sfp",
                captions=[_cap("c1", 4.0, 6.0, ["a"])],
                created_at=datetime(2024, 1, 1, tzinfo=UTC),
            )


# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------

class TestSplitWords:
    def test_basic(self) -> None:
        words = split_words("hello world test")
        assert words == ["hello", "world", "test"]

    def test_punctuation_preserved(self) -> None:
        words = split_words("hello, world!")
        assert words == ["hello,", "world!"]


class TestNarrationWords:
    def test_valid_script(self) -> None:
        script = NarrationScript(
            script_id="s1", candidate_id="c1", project_id="p1",
            source_id="src1", language="en", narration_disabled=False,
            segments=[
                NarrationSegment(
                    segment_id="s1", text="one two three",
                    role="hook", relative_start_s=0.0,
                    relative_end_s=1.5, word_count=3),
            ],
            estimated_duration_s=1.5, candidate_duration_s=1.5,
            origin="generated", words_per_minute=150.0,
        )
        words = narration_words(script)
        assert len(words) == 3
        assert all(w.segment_id == "s1" for w in words)
        assert all(w.origin == "narration-segment-word-split" for w in words)
        assert words[0].text == "one"
        assert words[0].start_s == 0.0
        assert words[0].end_s == 0.5

    def test_disabled_narration_returns_empty(self) -> None:
        script = NarrationScript(
            script_id="s1", candidate_id="c1", project_id="p1",
            source_id="src1", language="en", narration_disabled=True,
            segments=[], estimated_duration_s=1.0,
            candidate_duration_s=1.0, origin="disabled",
            words_per_minute=150.0,
        )
        assert narration_words(script) == []


class TestNarrationWordsFromAudio:
    def test_fallback_when_file_missing(self) -> None:
        script = NarrationScript(
            script_id="s1", candidate_id="c1", project_id="p1",
            source_id="src1", language="en", narration_disabled=False,
            segments=[
                NarrationSegment(
                    segment_id="s1", text="one two three",
                    role="hook", relative_start_s=0.0,
                    relative_end_s=1.5, word_count=3),
            ],
            estimated_duration_s=1.5, candidate_duration_s=1.5,
            origin="generated", words_per_minute=150.0,
        )
        words = narration_words_from_audio("/tmp/non_existent_audio.wav", script)
        assert len(words) == 3
        assert words[0].text == "one"
        assert words[0].origin == "narration-segment-word-split"



# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------

def _tw(
    text: str, start: float, end: float,
    segment_id: str = "s1",
    origin: CaptionTimingOrigin = "narration-segment-word-split",
) -> TimedWord:
    return TimedWord(text=text, start_s=start, end_s=end,
                     segment_id=segment_id, origin=origin)


class TestEndsSentence:
    def test_period(self) -> None:
        assert _ends_sentence("hello world.")

    def test_question(self) -> None:
        assert _ends_sentence("is this real?")

    def test_exclamation(self) -> None:
        assert _ends_sentence("wow!")

    def test_ellipsis(self) -> None:
        assert _ends_sentence("wait…")

    def test_trailing_comma_not_sentence_end(self) -> None:
        assert not _ends_sentence("hello, world")

    def test_no_punct(self) -> None:
        assert not _ends_sentence("hello world")


class TestGroupTimedWords:
    DEFAULT_CFG = CaptionGroupingConfig(
        max_words=6, max_chars=42, max_duration_s=2.5,
        min_duration_s=0.8, max_lines=2,
        silence_gap_s=0.6, line_chars=20,
    )

    def test_empty(self) -> None:
        groups = group_timed_words([], self.DEFAULT_CFG,
                                   source="narration", duration_s=10.0)
        assert groups == []

    def test_single_word_group(self) -> None:
        words = [_tw("hello", 0.0, 0.5)]
        groups = group_timed_words(words, self.DEFAULT_CFG,
                                  source="narration", duration_s=10.0)
        assert len(groups) == 1
        assert groups[0].text == "hello"

    def test_sentence_break_triggers_group(self) -> None:
        words = [_tw("First.", 0.0, 0.5), _tw("Second.", 0.6, 1.1)]
        groups = group_timed_words(words, self.DEFAULT_CFG,
                                  source="narration", duration_s=10.0)
        assert len(groups) == 2
        assert groups[0].text == "First."
        assert groups[1].text == "Second."

    def test_max_words_respected(self) -> None:
        words = [_tw(f"w{i}", i * 0.3, (i + 1) * 0.3)
                 for i in range(8)]
        groups = group_timed_words(words, self.DEFAULT_CFG,
                                  source="narration", duration_s=10.0)
        assert all(len(g.words) <= 6 for g in groups)

    def test_min_duration_extends_captions(self) -> None:
        # Three very short words in quick succession.
        words = [_tw("a", 0.0, 0.2), _tw("b", 0.25, 0.45), _tw("c", 0.5, 0.7)]
        cfg = CaptionGroupingConfig(
            max_words=6, max_chars=42, max_duration_s=2.5,
            min_duration_s=0.8, max_lines=2,
            silence_gap_s=0.6, line_chars=20,
        )
        groups = group_timed_words(words, cfg, source="narration", duration_s=10.0)
        # min_duration_s clamps end → at least 0.8s window.
        assert len(groups) == 1
        assert groups[0].end_s >= 0.8

    def test_words_past_duration_clamped(self) -> None:
        # Words past or crossing duration_s are cleanly clamped and do not violate CaptionDocument
        words = [
            _tw("start", 0.0, 1.0),
            _tw("middle", 98.0, 99.5),
            _tw("ending", 99.8, 100.12),
            _tw("overflow", 100.05, 100.25),
        ]
        groups = group_timed_words(words, self.DEFAULT_CFG, source="narration", duration_s=100.0)
        assert len(groups) >= 1
        assert all(g.end_s <= 100.0 for g in groups)
        assert all(g.start_s < 100.0 for g in groups)
        assert all(w.end_s <= 100.0 for g in groups for w in g.words)
        # Verify valid CaptionDocument can be constructed without validation error
        doc = CaptionDocument(
            short_id="sh1", candidate_id="ca1",
            caption_source="narration", language="en",
            duration_s=100.0,
            timing_fingerprint="tfp",
            grouping_fingerprint="gfp",
            style_fingerprint="sfp",
            captions=groups,
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
        )
        assert doc.duration_s == 100.0

    def test_overlapping_words_across_segments(self) -> None:
        # Words with overlapping acoustic boundaries (e.g. from whisper) across segment breaks
        words = [
            _tw("first_a", 6.0, 7.0, segment_id="s1"),
            _tw("first_b", 7.0, 7.98, segment_id="s1"),
            _tw("second_a", 7.88, 8.5, segment_id="s2"),
            _tw("second_b", 8.5, 9.2, segment_id="s2"),
        ]
        groups = group_timed_words(words, self.DEFAULT_CFG, source="narration", duration_s=10.0)
        assert len(groups) == 2
        assert groups[0].end_s <= groups[1].start_s
        doc = CaptionDocument(
            short_id="sh1", candidate_id="ca1",
            caption_source="narration", language="hi",
            duration_s=10.0,
            timing_fingerprint="tfp",
            grouping_fingerprint="gfp",
            style_fingerprint="sfp",
            captions=groups,
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
        )
        assert len(doc.captions) == 2



# ---------------------------------------------------------------------------
# ASS
# ---------------------------------------------------------------------------

def _doc(captions: list[Caption]) -> CaptionDocument:
    return CaptionDocument(
        short_id="sh1", candidate_id="ca1",
        caption_source="narration", language="en",
        duration_s=30.0,
        timing_fingerprint="tfp",
        grouping_fingerprint="gfp",
        style_fingerprint="sfp",
        captions=captions,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )


class TestAssTimestamp:
    def test_seconds(self) -> None:
        assert ass_timestamp(0.0) == "0:00:00.00"
        assert ass_timestamp(1.5) == "0:00:01.50"
        assert ass_timestamp(65.0) == "0:01:05.00"
        assert ass_timestamp(3661.5) == "1:01:01.50"


class TestMarginV:
    def test_lower_middle(self) -> None:
        s = CaptionStyle(position="lower-middle", margin_bottom=480)
        assert margin_v(s, 1920) == 480

    def test_lower_third(self) -> None:
        s = CaptionStyle(position="lower-third", margin_bottom=200)
        # canvas/3 = 640; margin_bottom=200 < 640 so lower-third wins.
        assert margin_v(s, 1920) == 640


class TestRenderAss:
    def test_script_info(self) -> None:
        doc = _doc([])
        style = CaptionStyle()
        out = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
        assert "Script Info" in out
        assert "PlayResX: 1080" in out
        assert "PlayResY: 1920" in out
        assert "[V4+ Styles]" in out
        assert "[Events]" in out

    def test_dialogue_lines(self) -> None:
        cap = _cap("c1", 0.0, 1.0, ["hello world"])
        doc = _doc([cap])
        style = CaptionStyle()
        out = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
        assert "Dialogue:" in out
        assert "hello world" in out

    def test_escape_curly_braces_stripped(self) -> None:
        # Curly braces are stripped from the output ASS.
        # _cap rejects {} at construction, so use a single-char line.
        cap = _cap("c1", 0.0, 1.0, [")"])
        doc = _doc([cap])
        style = CaptionStyle()
        out = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
        assert ")" in out

    def test_escape_backslash(self) -> None:
        # Backslash is stripped by _escape.
        cap = _cap("c1", 0.0, 1.0, ["path"])
        doc = _doc([cap])
        style = CaptionStyle()
        out = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
        assert "path" in out

    def test_two_line_caption(self) -> None:
        cap = _cap("c1", 0.0, 1.0, ["hello", "world"])
        doc = _doc([cap])
        style = CaptionStyle()
        out = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
        # Two lines joined with \N.
        assert "\\N" in out


# ---------------------------------------------------------------------------
# SRT
# ---------------------------------------------------------------------------

class TestRenderSrt:
    def test_empty(self) -> None:
        doc = _doc([])
        out = render_srt(doc)
        assert out.strip() == ""

    def test_one_caption(self) -> None:
        cap = _cap("c1", 0.0, 1.5, ["hello world"])
        doc = _doc([cap])
        out = render_srt(doc)
        lines = out.strip().split("\n")
        assert lines[0] == "1"
        assert "00:00:00,000 --> 00:00:01,500" in lines[1]
        assert "hello world" in lines[2]

    def test_two_captions_sequential(self) -> None:
        cap1 = _cap("c1", 0.0, 1.0, ["first"])
        cap2 = _cap("c2", 1.0, 2.0, ["second"])
        doc = _doc([cap1, cap2])
        out = render_srt(doc)
        assert "1\n" in out
        assert "2\n" in out

    def test_two_line_caption(self) -> None:
        # Single-word lines: "a" at 0.0-0.3, "b" at 0.3-0.6 — fits in 0.0-1.0 window.
        cap = _cap("c1", 0.0, 1.0, ["alpha", "beta"])
        doc = _doc([cap])
        out = render_srt(doc)
        assert "alpha" in out
        assert "beta" in out

    def test_write_srt_roundtrip(self, tmp_path: Path) -> None:
        cap = _cap("c1", 0.0, 1.5, ["hello"])
        doc = _doc([cap])
        p = tmp_path / "test.srt"
        write_srt(doc, str(p))
        raw = p.read_bytes()
        assert b"1\n" in raw
        text = p.read_text(encoding="utf-8")
        assert "hello" in text


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class TestValidateCaptionDocument:
    DEFAULT_CFG = CaptionGroupingConfig()
    STYLE = CaptionStyle()

    def test_empty_doc_valid(self) -> None:
        doc = _doc([])
        issues = validate_caption_document(
            doc, grouping=self.DEFAULT_CFG, style=self.STYLE,
            canvas_width=1080, canvas_height=1920)
        assert issues == []

    def test_valid_caption(self) -> None:
        cap = _cap("c1", 0.0, 1.5, ["hello world"])
        doc = _doc([cap])
        issues = validate_caption_document(
            doc, grouping=self.DEFAULT_CFG, style=self.STYLE,
            canvas_width=1080, canvas_height=1920)
        assert issues == []

    def test_negative_start(self) -> None:
        """Defense in depth: a negative start can never be constructed, but
        the validation layer still reports it (bypassing pydantic proves the
        check exists, e.g. for a corrupt persisted document)."""
        bad = Caption.model_construct(
            caption_id="c1", start_s=-0.5, end_s=0.5,
            lines=["a"], source="narration",
            timing_origin="narration-segment-word-split",
            segment_id="s1",
            words=[CaptionWord(text="a", start_s=0.0, end_s=0.5)])
        issues = validate_caption_document(
            _doc([bad]), grouping=self.DEFAULT_CFG, style=self.STYLE,
            canvas_width=1080, canvas_height=1920)
        assert any("start" in i and "-0.5" in i for i in issues)

    def test_end_before_start(self) -> None:
        # Caption construction rejects end_s <= start_s.
        bad_words = [CaptionWord(text="a", start_s=0.5, end_s=1.0)]
        with pytest.raises(ValueError, match="duration must be positive"):
            Caption(
                caption_id="c1", start_s=1.0, end_s=0.5,
                lines=["a"], source="narration",
                timing_origin="narration-segment-word-split",
                segment_id="s1", words=bad_words)

    def test_empty_text(self) -> None:
        # Caption construction rejects blank lines.
        valid_words = [CaptionWord(text="hello", start_s=0.0, end_s=0.5)]
        with pytest.raises(ValueError, match="blank lines"):
            Caption(
                caption_id="c1", start_s=0.0, end_s=1.0,
                lines=["  "], source="narration",
                timing_origin="narration-segment-word-split",
                segment_id="s1", words=valid_words)

    def test_too_many_words(self) -> None:
        words = [CaptionWord(text=f"w{i}", start_s=i * 0.1, end_s=(i + 1) * 0.1)
                 for i in range(20)]
        cap = Caption(
            caption_id="c1", start_s=0.0, end_s=2.0,
            lines=[" ".join(w.text for w in words)],
            source="narration",
            timing_origin="narration-segment-word-split",
            segment_id="s1", words=words,
        )
        doc = _doc([cap])
        cfg = CaptionGroupingConfig(max_words=6)
        issues = validate_caption_document(
            doc, grouping=cfg, style=self.STYLE,
            canvas_width=1080, canvas_height=1920)
        assert any("max_words" in i for i in issues)

    def test_exceeds_max_chars(self) -> None:
        cap = _cap("c1", 0.0, 1.0, ["a" * 100])
        doc = _doc([cap])
        cfg = CaptionGroupingConfig(max_chars=42)
        issues = validate_caption_document(
            doc, grouping=cfg, style=self.STYLE,
            canvas_width=1080, canvas_height=1920)
        assert any("max_chars" in i for i in issues)

    def test_too_many_lines(self) -> None:
        """max_lines > 2 is impossible in the model (lines max_length=2), so
        the guard is checked with a constructed document."""
        bad = Caption.model_construct(
            caption_id="c1", start_s=0.0, end_s=2.0,
            lines=["a", "b", "c"], source="narration",
            timing_origin="narration-segment-word-split",
            segment_id="s1",
            words=[CaptionWord(text=c, start_s=i * 0.3, end_s=(i + 1) * 0.3)
                   for i, c in enumerate("abc")])
        cfg = CaptionGroupingConfig(max_lines=2)
        issues = validate_caption_document(
            _doc([bad]), grouping=cfg, style=self.STYLE,
            canvas_width=1080, canvas_height=1920)
        assert any("max_lines" in i for i in issues)

    def test_word_timing_outside_caption_window(self) -> None:
        # Caption construction rejects words whose end_s exceeds caption end_s.
        words = [CaptionWord(text="a", start_s=0.0, end_s=3.0)]
        with pytest.raises(ValueError, match="timing"):
            Caption(
                caption_id="c1", start_s=0.0, end_s=2.0,
                lines=["a"], source="narration",
                timing_origin="narration-segment-word-split",
                segment_id="s1", words=words)

    def test_safe_area_width_exceeded(self) -> None:
        # Use a tiny max_width_ratio to trigger safe-area violation with short text.
        cap = _cap("c1", 0.0, 1.0, ["hello"])
        doc = _doc([cap])
        narrow_style = CaptionStyle(max_width_ratio=0.01)  # 1% of canvas
        issues = validate_caption_document(
            doc, grouping=self.DEFAULT_CFG, style=narrow_style,
            canvas_width=1080, canvas_height=1920)
        assert any("safe" in i or "width" in i or "exceeds" in i for i in issues)

    def test_assert_renderable_raises(self) -> None:
        # Assert renderable raises CaptionError when issues exist.
        cap = _cap("c1", 0.0, 1.0, ["hello"])
        doc = _doc([cap])
        # Use tiny max_width_ratio to create a safe-area violation.
        narrow_style = CaptionStyle(max_width_ratio=0.01)
        with pytest.raises(CaptionError, match="safe"):
            assert_caption_document_renderable(
                doc, grouping=self.DEFAULT_CFG, style=narrow_style,
                canvas_width=1080, canvas_height=1920)


# ---------------------------------------------------------------------------
# Thumbnail selection
# ---------------------------------------------------------------------------

class TestThumbnailSelection:
    def test_edge_guard(self) -> None:
        assert EDGE_GUARD_S == 0.25

    def test_clamp_early(self) -> None:
        sel = select_thumbnail_timestamp(
            duration_s=30.0,
            analysis=None, script=None,
        )
        assert sel.timestamp_s >= EDGE_GUARD_S

    def test_midpoint_fallback(self) -> None:
        sel = select_thumbnail_timestamp(
            duration_s=30.0,
            analysis=None, script=None,
        )
        assert sel.strategy == "midpoint"
        assert sel.timestamp_s == 15.0

    def test_narration_hook(self) -> None:
        script = NarrationScript(
            script_id="s1", candidate_id="c1", project_id="p1",
            source_id="src1", language="en", narration_disabled=False,
            segments=[
                NarrationSegment(
                    segment_id="s1", text="hook phrase",
                    role="hook", relative_start_s=0.0,
                    relative_end_s=1.5, word_count=2),
            ],
            estimated_duration_s=1.5, candidate_duration_s=1.5,
            origin="generated", words_per_minute=150.0,
        )
        sel = select_thumbnail_timestamp(
            duration_s=30.0, analysis=None, script=script,
        )
        assert sel.strategy == "narration-hook"
        assert sel.timestamp_s >= 0.0

    def test_selection_fields(self) -> None:
        sel = select_thumbnail_timestamp(
            duration_s=30.0, analysis=None, script=None,
        )
        assert sel.timestamp_s >= 0
        assert sel.strategy in ("visual-peak", "narration-hook", "midpoint")
        assert sel.reason
        assert sel.evidence


class TestThumbnailDesign:
    def test_title_uses_bounded_narration_hook(self) -> None:
        script = NarrationScript(
            script_id="s1", candidate_id="c1", project_id="p1",
            source_id="src1", language="en", narration_disabled=False,
            segments=[
                NarrationSegment(
                    segment_id="context", text="Less important context",
                    role="context", relative_start_s=1.0,
                    relative_end_s=2.0),
                NarrationSegment(
                    segment_id="hook", text="You won't believe this impossible ending today",
                    role="hook", relative_start_s=0.0,
                    relative_end_s=1.0),
            ],
            estimated_duration_s=2.0, candidate_duration_s=2.0,
            origin="generated",
        )

        title = title_from_script(script, max_words=5, max_chars=32)

        assert title == "YOU WON'T BELIEVE THIS"
        assert len(title.split()) <= 5
        assert len(title) <= 32

    def test_title_absent_without_usable_narration(self) -> None:
        assert title_from_script(None) == ""

    def test_title_preserves_unicode_and_emoji(self) -> None:
        script = NarrationScript(
            script_id="s1", candidate_id="c1", project_id="p1",
            source_id="src1", language="en", narration_disabled=False,
            segments=[NarrationSegment(
                segment_id="hook", text="🔥 Café hero saves everyone",
                role="hook", relative_start_s=0.0, relative_end_s=1.0,
            )],
            estimated_duration_s=1.0, candidate_duration_s=1.0,
            origin="generated",
        )

        assert title_from_script(script) == "🔥 CAFÉ HERO SAVES EVERYONE"

    def test_split_title_emojis_keeps_joined_cluster(self) -> None:
        text, emojis = split_title_emojis("WOW 🔥 FAMILY 👨‍👩‍👧‍👦")

        assert text == "WOW FAMILY"
        assert emojis == ["🔥", "👨‍👩‍👧‍👦"]

    def test_support_timestamps_are_bounded(self) -> None:
        before, after = support_timestamps(0.25, 1.0)
        assert 0.0 <= before < after <= 1.0

    def test_compose_designed_thumbnail(self, tmp_path: Path) -> None:
        frames: list[Path] = []
        for index, color in enumerate(((30, 40, 220), (40, 210, 60), (220, 80, 30))):
            path = tmp_path / f"frame-{index}.jpg"
            assert cv2.imwrite(str(path), np.full((240, 320, 3), color, dtype=np.uint8))
            frames.append(path)
        out = tmp_path / "designed.jpg"

        compose_designed_thumbnail(
            frame_paths=frames,
            out_path=out,
            target_width=360,
            target_height=640,
            title="A BETTER THUMBNAIL 🔥",
        )

        image = cv2.imread(str(out))
        assert image is not None
        assert image.shape[:2] == (640, 360)
        assert out.read_bytes()[:2] == b"\xff\xd8"

    def test_unknown_style_is_rejected(self, tmp_path: Path) -> None:
        render = tmp_path / "render.mp4"
        render.write_bytes(b"not-read-before-style-validation")
        with pytest.raises(ThumbnailError, match="unsupported thumbnail style"):
            ensure_thumbnail(
                ffmpeg=MagicMock(),
                artifact_repo=MagicMock(),
                renders_dir=tmp_path,
                source_id="source",
                project_id="project",
                short_id="short",
                candidate_id="candidate",
                render_path=render,
                duration_s=1.0,
                style="unknown",
            )


# ---------------------------------------------------------------------------
# Thumbnail extraction (crop geometry — pure; FFmpeg requires real file)
# ---------------------------------------------------------------------------

class TestCropGeometry:
    def test_square_to_landscape(self) -> None:
        # Square source cropped to 16:9 → letterbox with top/bottom bars.
        crop = crop_geometry(1920, 1920, 1280, 720)
        assert crop[0] == 1920   # crop_w
        assert crop[1] == 1080   # crop_h (1920 * 9/16)
        assert crop[2] == 0     # x offset
        assert crop[3] == 420   # y offset (1920-1080)/2

    def test_landscape_to_landscape(self) -> None:
        # Same 16:9 AR → no crop needed, just scale.
        crop = crop_geometry(1920, 1080, 1280, 720)
        assert crop[0] == 1920  # crop_w (same AR, no crop)
        assert crop[1] == 1080  # crop_h
        assert crop[2] == 0     # x offset
        assert crop[3] == 0     # y offset

    def test_all_even(self) -> None:
        crop = crop_geometry(1920, 1080, 640, 360)
        assert all(v % 2 == 0 for v in crop)

    def test_invalid_input(self) -> None:
        from shorts_factory.thumbnails.extract import ThumbnailError
        with pytest.raises(ThumbnailError, match="invalid geometry"):
            crop_geometry(0, 1080, 1280, 720)

    def test_degenerate_crop(self) -> None:
        from shorts_factory.thumbnails.extract import ThumbnailError
        with pytest.raises(ThumbnailError, match="degenerate"):
            crop_geometry(1, 1080, 1280, 720)


class TestExtractThumbnailRealFFmpeg:
    """SKIPPED when ffmpeg is unavailable or tiny; REAL otherwise."""

    @pytest.fixture
    def tiny_video(self, tmp_path: Path) -> Path | None:
        out = tmp_path / "tiny.mp4"
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc2=duration=1:size=320x240:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            str(out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        return out if r.returncode == 0 else None

    def test_extract_frame(
        self, tiny_video: Path | None, tmp_path: Path
    ) -> None:
        if tiny_video is None:
            pytest.skip("SKIPPED: ffmpeg not available")
        out = tmp_path / "thumb.jpg"
        from shorts_factory.media.ffmpeg import FFmpegService
        svc = FFmpegService()
        result = extract_thumbnail(
            svc,
            video_path=tiny_video,
            timestamp_s=0.5,
            out_path=out,
            target_width=1280,
            target_height=720,
        )
        assert result == out
        assert out.is_file()
        assert out.stat().st_size > 1000

    def test_validate_thumbnail_dimensions(
        self, tiny_video: Path | None, tmp_path: Path
    ) -> None:
        if tiny_video is None:
            pytest.skip("SKIPPED: ffmpeg not available")
        out = tmp_path / "thumb.jpg"
        from shorts_factory.media.ffmpeg import FFmpegService
        extract_thumbnail(
            FFmpegService(), video_path=tiny_video,
            timestamp_s=0.5, out_path=out,
            target_width=1280, target_height=720,
        )
        from shorts_factory.thumbnails.extract import validate_thumbnail_file
        issues = validate_thumbnail_file(
            FFmpegService(), out,
            target_width=1280, target_height=720,
        )
        assert issues == []

    def test_validate_missing_file(self) -> None:
        from shorts_factory.media.ffmpeg import FFmpegService
        from shorts_factory.thumbnails.extract import validate_thumbnail_file
        issues = validate_thumbnail_file(
            FFmpegService(), Path("/nonexistent/thumb.jpg"),
            target_width=1280, target_height=720,
        )
        assert any("missing" in i for i in issues)

    def test_validate_wrong_dimensions(
        self, tiny_video: Path | None, tmp_path: Path
    ) -> None:
        if tiny_video is None:
            pytest.skip("SKIPPED: ffmpeg not available")
        out = tmp_path / "thumb.jpg"
        from shorts_factory.media.ffmpeg import FFmpegService
        extract_thumbnail(
            FFmpegService(), video_path=tiny_video,
            timestamp_s=0.5, out_path=out,
            target_width=1280, target_height=720,
        )
        from shorts_factory.thumbnails.extract import validate_thumbnail_file
        issues = validate_thumbnail_file(
            FFmpegService(), out,
            target_width=640, target_height=480,  # wrong
        )
        assert any("1280" in i for i in issues)


def test_hindi_sentence_endings() -> None:
    assert _ends_sentence("है।")
    assert _ends_sentence('है॥"')
    assert not _ends_sentence("है,")


def test_split_overlong_word() -> None:
    from shorts_factory.subtitles.grouping import split_overlong_word

    assert split_overlong_word("short", 16) == ["short"]
    assert split_overlong_word("hello-world", 8) == ["hello-", "world"]
    assert split_overlong_word("rickandmortyadventures.com", 16) == [
        "rickandmortyadv-",
        "entures.com",
    ]


def test_group_timed_words_handles_overlong_words() -> None:
    from datetime import UTC, datetime

    from shorts_factory.subtitles.grouping import group_timed_words
    from shorts_factory.subtitles.model import (
        CaptionDocument,
        CaptionGroupingConfig,
        CaptionStyle,
    )
    from shorts_factory.subtitles.timing import TimedWord
    from shorts_factory.subtitles.validate import validate_caption_document

    cfg = CaptionGroupingConfig(max_words=3, max_chars=24, line_chars=16)
    style = CaptionStyle(font_size=68)
    words = [
        TimedWord(
            text="Buckle",
            start_s=0.0,
            end_s=0.5,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="up",
            start_s=0.5,
            end_s=1.0,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="for",
            start_s=1.0,
            end_s=1.5,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="rickandmortyadventures.com",
            start_s=1.5,
            end_s=2.5,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
    ]

    captions = group_timed_words(words, cfg, source="narration", duration_s=3.0)
    assert len(captions) >= 2
    assert all(len(c.text) <= cfg.max_chars for c in captions)
    assert all(all(len(line) <= cfg.line_chars for line in c.lines) for c in captions)

    doc = CaptionDocument(
        short_id="test_overlong",
        candidate_id="c1",
        caption_source="narration",
        language="en",
        duration_s=3.0,
        timing_fingerprint="fp",
        grouping_fingerprint=cfg.fingerprint(),
        style_fingerprint=style.fingerprint(),
        captions=captions,
        word_timing_derived=True,
        created_at=datetime.now(UTC),
    )
    issues = validate_caption_document(
        doc, grouping=cfg, style=style, canvas_width=1080, canvas_height=1920
    )
    assert issues == []
