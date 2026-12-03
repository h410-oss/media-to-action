from abc import ABC, abstractmethod
from pathlib import Path

from backend.app.core.config import get_settings
from backend.app.schemas.domain import Segment


class TranscriptionError(RuntimeError):
    pass


class TransientTranscriptionError(TranscriptionError):
    pass


class BaseTranscriber(ABC):
    @abstractmethod
    def transcribe(self, audio_path: Path, offset_seconds: float = 0) -> list[Segment]:
        """Transcribe one normalized audio chunk, applying its offset to timestamps."""


class GroqWhisperTranscriber(BaseTranscriber):
    def __init__(self) -> None:
        settings = get_settings()
        if not settings.groq_api_key:
            raise TranscriptionError("GROQ_API_KEY is required for the Groq transcription backend")
        try:
            from groq import Groq
        except ImportError as exc:  # pragma: no cover
            raise TranscriptionError("Install the groq package to use Groq transcription") from exc
        self.client = Groq(api_key=settings.groq_api_key.get_secret_value())
        self.model = settings.groq_whisper_model

    def transcribe(self, audio_path: Path, offset_seconds: float = 0) -> list[Segment]:
        try:
            with audio_path.open("rb") as audio_file:
                result = self.client.audio.transcriptions.create(
                    file=(audio_path.name, audio_file.read(), "audio/wav"),
                    model=self.model,
                    response_format="verbose_json",
                    timestamp_granularities=["segment"],
                )
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            if status == 429 or (isinstance(status, int) and status >= 500) or exc.__class__.__name__.endswith(("ConnectionError", "Timeout")):
                raise TransientTranscriptionError(str(exc)) from exc
            raise TranscriptionError(str(exc)) from exc

        items = getattr(result, "segments", None) or []
        segments = []
        for index, item in enumerate(items):
            text = str(getattr(item, "text", "")).strip()
            if not text:
                continue
            start = float(getattr(item, "start", 0) or 0) + offset_seconds
            segments.append(Segment(id=f"speech-{index:05d}", timestamp=start, speaker=None, text=text))
        if not segments and getattr(result, "text", "").strip():
            segments.append(Segment(id="speech-00000", timestamp=offset_seconds, speaker=None, text=result.text.strip()))
        return segments


class FasterWhisperTranscriber(BaseTranscriber):
    def __init__(self) -> None:
        settings = get_settings()
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionError("Install requirements-local-whisper.txt to use faster-whisper") from exc
        self.model = WhisperModel(settings.faster_whisper_model, device=settings.faster_whisper_device)

    def transcribe(self, audio_path: Path, offset_seconds: float = 0) -> list[Segment]:
        try:
            chunks, _info = self.model.transcribe(str(audio_path), vad_filter=True)
            return [
                Segment(
                    id=f"speech-{index:05d}",
                    timestamp=float(chunk.start) + offset_seconds,
                    speaker=None,
                    text=chunk.text.strip(),
                )
                for index, chunk in enumerate(chunks)
                if chunk.text.strip()
            ]
        except Exception as exc:
            raise TranscriptionError(str(exc)) from exc


def get_transcriber() -> BaseTranscriber:
    backend = get_settings().transcriber_backend.strip().lower()
    if backend == "groq":
        return GroqWhisperTranscriber()
    if backend in {"faster-whisper", "faster_whisper", "local"}:
        return FasterWhisperTranscriber()
    raise TranscriptionError(f"Unsupported TRANSCRIBER_BACKEND: {backend}")
