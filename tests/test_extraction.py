from backend.app.schemas.domain import Segment
from backend.app.services.extraction.service import _chunks


def test_long_transcript_segments_are_chunked_without_truncation():
    source = Segment(id="page-1", timestamp=None, speaker=None, text="x" * 50_000)
    chunks = list(_chunks([source], max_chars=10_000))
    pieces = [segment for chunk in chunks for segment in chunk]
    assert len(chunks) == 6
    assert "".join(segment.text for segment in pieces) == source.text
    assert all(len(chunk[0].text) <= 9_920 for chunk in chunks)
    assert [segment.id for segment in pieces] == [f"page-1:part-{index}" for index in range(1, 7)]
