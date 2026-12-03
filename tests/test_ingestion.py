from pathlib import Path

import pytest

from backend.app.schemas.domain import Mode, SourceType
from backend.app.services.ingestion.normalizer import IngestionError, normalize_path, normalize_text
from backend.app.services.ingestion.parsers import parse_subtitles


def test_normalize_text_creates_hash_and_segments():
    document = normalize_text("Decision: ship on Friday.\n\nAki will send the release notes.", Mode.MEETING)
    assert document.source_type == SourceType.TEXT
    assert len(document.doc_id) == 64
    assert [segment.id for segment in document.segments] == ["text-00000", "text-00001"]
    assert document.raw_text.startswith("Decision")


def test_vtt_parser_keeps_timestamps_and_speakers():
    segments = parse_subtitles(
        "WEBVTT\n\n00:00:02.500 --> 00:00:04.000\n<v Aki>Let's review the launch plan.</v>\n\n"
    )
    assert len(segments) == 1
    assert segments[0].timestamp == 2.5
    assert segments[0].speaker == "Aki"
    assert segments[0].text == "Let's review the launch plan."


def test_srt_parser_supports_comma_milliseconds():
    segments = parse_subtitles("1\n00:01:10,250 --> 00:01:13,000\nDeadline is next Tuesday.\n")
    assert segments[0].timestamp == 70.25


def test_normalize_path_rejects_unknown_extensions(tmp_path: Path):
    path = tmp_path / "archive.zip"
    path.write_bytes(b"not a supported input")
    with pytest.raises(IngestionError, match="Unsupported file extension"):
        normalize_path(path, Mode.MEETING, "a" * 64)


def test_pdf_normalization_preserves_page_evidence(tmp_path: Path):
    import fitz

    path = tmp_path / "brief.pdf"
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "The product reduces setup time by half.")
    document.save(path)
    document.close()

    normalized = normalize_path(path, Mode.BRIEFING, "b" * 64)
    assert normalized.source_type == SourceType.PDF
    assert normalized.metadata["page_count"] == 1
    assert normalized.segments[0].id == "page-1"
    assert "reduces setup time" in normalized.segments[0].text
