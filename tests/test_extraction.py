from backend.app.schemas.analysis import MeetingAnalysis
from backend.app.schemas.domain import Mode, NormalizedDocument, Segment, SourceType
from backend.app.services.extraction import service
from backend.app.services.extraction.service import _chunks


def test_long_transcript_segments_are_chunked_without_truncation():
    source = Segment(id="page-1", timestamp=None, speaker=None, text="x" * 50_000)
    chunks = list(_chunks([source], max_chars=10_000))
    pieces = [segment for chunk in chunks for segment in chunk]
    assert len(chunks) == 6
    assert "".join(segment.text for segment in pieces) == source.text
    assert all(len(chunk[0].text) <= 9_920 for chunk in chunks)
    assert [segment.id for segment in pieces] == [f"page-1:part-{index}" for index in range(1, 7)]


def test_chunked_extraction_merges_summary_and_category_arrays(monkeypatch):
    document = NormalizedDocument(
        doc_id="doc",
        source_type=SourceType.TEXT,
        mode=Mode.MEETING,
        raw_text="first second",
        segments=[
            Segment(id="one", timestamp=None, speaker=None, text="first"),
            Segment(id="two", timestamp=None, speaker=None, text="second"),
        ],
        metadata={},
    )
    outputs = [
        MeetingAnalysis(summary="概要の前半", decisions=[], qa=[], issues=[], actions=[]),
        MeetingAnalysis(summary="概要の後半", decisions=[], qa=[], issues=[], actions=[]),
    ]
    monkeypatch.setattr(service, "_chunks", lambda segments: [[segments[0]], [segments[1]]])
    monkeypatch.setattr(service, "_call_groq", lambda _document, _chunk: outputs.pop(0))

    result = service.extract_document(document)

    assert result.summary == "概要の前半\n\n概要の後半"

