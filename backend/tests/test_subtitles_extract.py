"""Unit tests for embedded subtitle stream parsing and extraction."""

from shorts_factory.media.ffmpeg import SubtitleStreamInfo
from shorts_factory.media.transcribe import (
    build_transcript_document,
    parse_srt_to_raw_transcription,
)


def test_parse_srt_to_raw_transcription():
    sample_srt = """
1
00:00:01,200 --> 00:00:04,500
Hello Doraemon, what is this magic gadget?

2
00:00:05,000 --> 00:00:08,250
<i>Be careful</i> with it Nobita! It can shrink anything.
"""
    raw = parse_srt_to_raw_transcription(sample_srt, language="en", duration_s=10.0)
    assert len(raw.segments) == 2
    assert raw.language == "en"
    assert raw.duration_s == 10.0

    # First segment check
    seg1 = raw.segments[0]
    assert seg1.start == 1.2
    assert seg1.end == 4.5
    assert seg1.text == "Hello Doraemon, what is this magic gadget?"
    assert len(seg1.words) == 7
    assert seg1.words[0].word == "Hello"
    assert seg1.words[0].start == 1.2

    # Second segment check (HTML tags stripped)
    seg2 = raw.segments[1]
    assert seg2.start == 5.0
    assert seg2.end == 8.25
    assert "Be careful with it Nobita!" in seg2.text
    assert "<i>" not in seg2.text


def test_build_transcript_document_from_subtitles():
    sample_srt = """
1
00:01:00,000 --> 00:01:03,000
Gian took the gadget by force.
"""
    raw = parse_srt_to_raw_transcription(sample_srt, language="en", duration_s=120.0)
    doc = build_transcript_document(
        raw,
        source_sha256="c" * 64,
        provenance={"model": "embedded_subtitle_stream", "stream_index": 0},
    )
    assert doc.source_sha256 == "c" * 64
    assert len(doc.segments) == 1
    assert doc.segments[0].start == 60.0
    assert doc.segments[0].end == 63.0
    assert doc.segments[0].text == "Gian took the gadget by force."
    assert doc.model == "embedded_subtitle_stream"


def test_subtitle_stream_info_structure():
    info = SubtitleStreamInfo(
        index=2,
        stream_index=0,
        codec="subrip",
        language="eng",
        title="English Full Dialogue",
        is_default=True,
        is_forced=False,
    )
    assert info.stream_index == 0
    assert info.language == "eng"
    assert info.is_default is True
