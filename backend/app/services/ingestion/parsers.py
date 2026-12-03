import re
from pathlib import Path

from backend.app.schemas.domain import Segment

_TIMING = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{1,3})\s+-->\s+"
    r"(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{1,3})"
)
_VTT_SPEAKER = re.compile(r"<v(?:\s+([^>]+))?>(.*?)</v>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")


def parse_timestamp(value: str) -> float:
    value = value.strip().replace(",", ".")
    parts = value.split(":")
    if len(parts) == 2:
        hours = 0
        minutes, seconds = parts
    elif len(parts) == 3:
        hours, minutes, seconds = parts
    else:
        raise ValueError(f"Unsupported subtitle timestamp: {value}")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_subtitles(content: str) -> list[Segment]:
    lines = content.replace("\ufeff", "").splitlines()
    segments: list[Segment] = []
    index = 0
    cursor = 0
    while cursor < len(lines):
        match = _TIMING.search(lines[cursor])
        if not match:
            cursor += 1
            continue
        timestamp = parse_timestamp(match.group("start"))
        cursor += 1
        cue_lines: list[str] = []
        while cursor < len(lines) and lines[cursor].strip():
            cue_lines.append(lines[cursor].strip())
            cursor += 1
        cue = " ".join(cue_lines)
        speaker = None
        speaker_match = _VTT_SPEAKER.search(cue)
        if speaker_match:
            speaker = (speaker_match.group(1) or "").strip() or None
            cue = _VTT_SPEAKER.sub(lambda m: m.group(2), cue)
        cue = _TAG.sub("", cue).replace("&nbsp;", " ").strip()
        if cue:
            segments.append(Segment(id=f"cue-{index:05d}", timestamp=timestamp, speaker=speaker, text=cue))
            index += 1
        cursor += 1
    return segments


def parse_plain_text(text: str) -> list[Segment]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs and text.strip():
        paragraphs = [text.strip()]
    return [Segment(id=f"text-{index:05d}", timestamp=None, speaker=None, text=part) for index, part in enumerate(paragraphs)]


def parse_pdf(path: Path) -> tuple[str, list[Segment], int]:
    try:
        import fitz
    except ImportError as exc:  # pragma: no cover - dependency is installed in supported builds
        raise RuntimeError("PDF extraction requires PyMuPDF (fitz)") from exc

    page_texts: list[str] = []
    segments: list[Segment] = []
    with fitz.open(path) as document:
        for page_number, page in enumerate(document, start=1):
            text = page.get_text("text").strip()
            if text:
                page_texts.append(text)
                segments.append(Segment(id=f"page-{page_number}", timestamp=None, speaker=None, text=text))
        return "\n\n".join(page_texts), segments, len(document)
