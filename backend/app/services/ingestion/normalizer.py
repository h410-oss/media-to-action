import hashlib
from pathlib import Path

from backend.app.schemas.domain import Mode, NormalizedDocument, Segment, SourceType
from backend.app.services.ingestion.media import transcribe_media
from backend.app.services.ingestion.parsers import parse_pdf, parse_plain_text, parse_subtitles
from backend.app.services.ingestion.transcribers import get_transcriber

VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a"}
TEXT_EXTENSIONS = {".txt", ".md"}
SUBTITLE_EXTENSIONS = {".vtt", ".srt"}


class IngestionError(RuntimeError):
    pass


def content_hash(value: bytes | str) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def normalize_text(text: str, mode: Mode | str, filename: str | None = None, doc_id: str | None = None) -> NormalizedDocument:
    clean = text.strip()
    if not clean:
        raise IngestionError("Text input is empty")
    return NormalizedDocument(
        doc_id=doc_id or content_hash(text),
        source_type=SourceType.TEXT,
        mode=Mode(mode),
        raw_text=clean,
        segments=parse_plain_text(clean),
        metadata={"filename": filename, "character_count": len(clean)},
    )


def normalize_path(path: Path, mode: Mode | str, doc_id: str, filename: str | None = None) -> NormalizedDocument:
    extension = path.suffix.lower()
    label = filename or path.name
    try:
        if extension in TEXT_EXTENSIONS:
            return normalize_text(path.read_text(encoding="utf-8-sig"), mode, label, doc_id)
        if extension in SUBTITLE_EXTENSIONS:
            content = path.read_text(encoding="utf-8-sig")
            segments = parse_subtitles(content)
            if not segments:
                raise IngestionError("No subtitle cues were found")
            return NormalizedDocument(
                doc_id=doc_id,
                source_type=SourceType.SUBTITLE,
                mode=Mode(mode),
                raw_text="\n".join(segment.text for segment in segments),
                segments=segments,
                metadata={"filename": label, "cue_count": len(segments)},
            )
        if extension == ".pdf":
            raw_text, segments, page_count = parse_pdf(path)
            if not raw_text.strip():
                raise IngestionError("No selectable text was found in the PDF")
            return NormalizedDocument(
                doc_id=doc_id,
                source_type=SourceType.PDF,
                mode=Mode(mode),
                raw_text=raw_text,
                segments=segments,
                metadata={"filename": label, "page_count": page_count},
            )
        if extension in VIDEO_EXTENSIONS or extension in AUDIO_EXTENSIONS:
            segments_text, segments, duration = transcribe_media(path, get_transcriber())
            if not segments_text.strip():
                raise IngestionError("Transcription returned no text")
            source_type = SourceType.VIDEO if extension in VIDEO_EXTENSIONS else SourceType.AUDIO
            return NormalizedDocument(
                doc_id=doc_id,
                source_type=source_type,
                mode=Mode(mode),
                raw_text=segments_text,
                segments=segments,
                metadata={"filename": label, "duration_sec": duration, "segment_count": len(segments)},
            )
        raise IngestionError(f"Unsupported file extension: {extension or '(none)'}")
    except UnicodeDecodeError as exc:
        raise IngestionError("Text and subtitle files must be UTF-8 encoded") from exc
