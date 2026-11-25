"""Media intelligence package: FFmpeg service, hashing, ingestion, ASR, scenes."""

from .ffmpeg import AUDIO_CODEC, AUDIO_SAMPLE_RATE, FFmpegError, FFmpegService, MediaInfo
from .hashing import sha256_file, stable_fingerprint
from .ingest import (
    DuplicateSourceError,
    ImportResult,
    SourceImportError,
    SourceIngestor,
    SourceNotFoundError,
    UnsupportedFormatError,
)
from .scenes import (
    PySceneDetectDetector,
    RawScene,
    SceneDetector,
    SceneError,
    SceneItem,
    ScenesDocument,
    build_scenes_document,
)
from .transcribe import (
    FasterWhisperTranscriber,
    Qwen3ASRTranscriber,
    RawSegment,
    RawTranscription,
    RawWord,
    Transcriber,
    TranscriptionError,
    build_transcript_document,
    make_transcriber,
)
from .transcript import (
    TRANSCRIPT_SCHEMA_VERSION,
    TranscriptDocument,
    TranscriptSegment,
    TranscriptWord,
)

__all__ = [
    "AUDIO_CODEC", "AUDIO_SAMPLE_RATE", "FFmpegError", "FFmpegService", "MediaInfo",
    "sha256_file", "stable_fingerprint",
    "DuplicateSourceError", "ImportResult", "SourceImportError", "SourceIngestor",
    "SourceNotFoundError", "UnsupportedFormatError",
    "PySceneDetectDetector", "RawScene", "SceneDetector", "SceneError", "SceneItem",
    "ScenesDocument", "build_scenes_document",
    "FasterWhisperTranscriber", "Qwen3ASRTranscriber", "make_transcriber",
    "RawSegment", "RawTranscription", "RawWord",
    "Transcriber", "TranscriptionError", "build_transcript_document",
    "TRANSCRIPT_SCHEMA_VERSION", "TranscriptDocument", "TranscriptSegment",
    "TranscriptWord",
]
