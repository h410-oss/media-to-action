import json
import subprocess
from pathlib import Path

from backend.app.core.config import get_settings
from backend.app.schemas.domain import Segment
from backend.app.services.ingestion.transcribers import BaseTranscriber


class MediaProcessingError(RuntimeError):
    pass


def probe_duration(path: Path) -> float | None:
    settings = get_settings()
    try:
        result = subprocess.run(
            [settings.ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        duration = json.loads(result.stdout).get("format", {}).get("duration")
        return float(duration) if duration is not None else None
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, json.JSONDecodeError):
        return None


def transcribe_media(path: Path, transcriber: BaseTranscriber) -> tuple[str, list[Segment], float | None]:
    settings = get_settings()
    settings.media_temp_dir.mkdir(parents=True, exist_ok=True)
    duration = probe_duration(path)
    chunk_seconds = 480
    try:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="media-to-action-", dir=settings.media_temp_dir) as temp_dir:
            output_pattern = str(Path(temp_dir) / "chunk_%04d.wav")
            subprocess.run(
                [
                    settings.ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    "-f",
                    "segment",
                    "-segment_time",
                    str(chunk_seconds),
                    "-reset_timestamps",
                    "1",
                    output_pattern,
                ],
                check=True,
                capture_output=True,
                timeout=max(300, int((duration or 60) * 2)),
            )
            chunks = sorted(Path(temp_dir).glob("chunk_*.wav"))
            if not chunks:
                raise MediaProcessingError("ffmpeg did not produce an audio chunk")
            segments: list[Segment] = []
            for chunk_index, chunk in enumerate(chunks):
                offset = chunk_index * chunk_seconds
                for segment in transcriber.transcribe(chunk, offset_seconds=offset):
                    segments.append(segment.model_copy(update={"id": f"speech-{len(segments):05d}"}))
            return "\n".join(segment.text for segment in segments), segments, duration
    except FileNotFoundError as exc:
        raise MediaProcessingError(f"Executable not found: {exc.filename}; install ffmpeg") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
        raise MediaProcessingError(f"ffmpeg failed: {detail[-2000:]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaProcessingError("Media conversion exceeded its time limit") from exc
