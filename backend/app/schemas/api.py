from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.app.models.job import ItemStatus, JobStatus


class TextJobCreate(BaseModel):
    text: str = Field(min_length=1, max_length=5_000_000)
    mode: str = Field(pattern="^(meeting|briefing)$")
    filename: str | None = Field(default="pasted-text.txt", max_length=255)


class ItemPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    detail: str | None = Field(default=None, min_length=1)
    owner: str | None = Field(default=None, max_length=255)
    due_date: str | None = Field(default=None, max_length=80)
    labels: list[str] | None = None
    selected: bool | None = None


class ActionItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    title: str
    detail: str
    owner: str | None
    due_date: str | None
    labels: list[str]
    evidence_quote: str
    evidence_timestamp: float | None
    selected: bool
    status: ItemStatus
    issue_url: str | None
    issue_number: int | None
    error_message: str | None
    attempts: int


class JobResponse(BaseModel):
    id: str
    doc_id: str
    mode: str
    source_type: str
    filename: str | None
    status: JobStatus
    progress: str
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    items: list[ActionItemResponse]
