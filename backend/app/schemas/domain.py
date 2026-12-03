from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SourceType(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    TEXT = "text"
    PDF = "pdf"
    SUBTITLE = "subtitle"


class Mode(str, Enum):
    MEETING = "meeting"
    BRIEFING = "briefing"


class Segment(BaseModel):
    id: str
    timestamp: float | None = None
    speaker: str | None = None
    text: str


class NormalizedDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(min_length=64, max_length=64)
    source_type: SourceType
    mode: Mode
    raw_text: str
    segments: list[Segment]
    metadata: dict[str, Any] = Field(default_factory=dict)
