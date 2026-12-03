from pydantic import BaseModel, ConfigDict, Field


class StrictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(StrictOutput):
    timestamp: float | None
    quote: str = Field(min_length=1)


class QuestionAnswer(StrictOutput):
    question: str = Field(min_length=1)
    answer: str | None
    evidence: list[Evidence] = Field(min_length=1)


class Decision(StrictOutput):
    title: str = Field(min_length=1)
    detail: str = Field(min_length=1)
    labels: list[str]
    evidence: Evidence


class IssueFinding(StrictOutput):
    title: str = Field(min_length=1)
    detail: str = Field(min_length=1)
    owner: str | None
    due_date: str | None
    labels: list[str]
    evidence: Evidence


class MeetingTask(StrictOutput):
    title: str = Field(min_length=1)
    detail: str = Field(min_length=1)
    owner: str | None
    due_date: str | None
    labels: list[str]
    evidence: Evidence


class MeetingAnalysis(StrictOutput):
    summary: str = Field(min_length=1)
    decisions: list[Decision]
    qa: list[QuestionAnswer]
    issues: list[IssueFinding]
    actions: list[MeetingTask]


class BriefingPoint(StrictOutput):
    title: str = Field(min_length=1)
    detail: str = Field(min_length=1)
    labels: list[str]
    evidence: Evidence


class BriefingAction(StrictOutput):
    title: str = Field(min_length=1)
    detail: str = Field(min_length=1)
    due_date: str | None
    labels: list[str]
    evidence: Evidence


class BriefingAnalysis(StrictOutput):
    summary: str = Field(min_length=1)
    key_points: list[BriefingPoint]
    strengths: list[BriefingPoint]
    qa: list[QuestionAnswer]
    next_actions: list[BriefingAction]

