import hashlib
import json
from uuid import uuid4

import pytest

from backend.app.models.job import Job, JobStatus
from backend.app.schemas.analysis import BriefingAnalysis, MeetingAnalysis
from backend.app.services.job_state import InvalidJobTransition, transition_job
from backend.app.workers.tasks import _flatten_analysis


def make_job(status=JobStatus.QUEUED):
    doc_id = hashlib.sha256(b"source").hexdigest()
    return Job(
        id=str(uuid4()),
        idempotency_key=hashlib.sha256(f"{doc_id}:meeting".encode()).hexdigest(),
        doc_id=doc_id,
        mode="meeting",
        source_type="text",
        source_text="Decision: ship.",
        status=status,
        progress="Queued",
    )


def test_state_machine_accepts_happy_path_and_rejects_skipping_review(db_session):
    job = make_job()
    db_session.add(job)
    db_session.flush()
    transition_job(db_session, job, JobStatus.NORMALIZING, "Normalizing")
    transition_job(db_session, job, JobStatus.ANALYZING, "Analyzing")
    transition_job(db_session, job, JobStatus.WAITING_REVIEW, "Review")
    db_session.commit()
    assert job.status == JobStatus.WAITING_REVIEW
    with pytest.raises(InvalidJobTransition):
        transition_job(db_session, job, JobStatus.COMPLETED)


def test_item_idempotency_key_is_stable_for_replayed_analysis():
    job = make_job()
    analysis = MeetingAnalysis.model_validate(
        {
            "summary": "Release timing was discussed.",
            "decisions": [{"title": "Ship Friday", "detail": "Release on Friday", "labels": ["release"], "evidence": {"timestamp": 10.0, "quote": "Let's ship on Friday."}}],
            "qa": [],
            "issues": [],
            "actions": [{"title": "Draft release notes", "detail": "Prepare the notes.", "owner": "Aki", "due_date": None, "labels": [], "evidence": {"timestamp": 20.0, "quote": "Aki will draft the notes."}}],
        }
    )
    first = _flatten_analysis(job, analysis.model_dump())
    second = _flatten_analysis(job, analysis.model_dump())
    assert first[0].id == second[0].id
    assert first[0].idempotency_key == second[0].idempotency_key
    assert first[0].selected is False
    assert first[1].selected is True


def test_analysis_schema_contains_no_untyped_extra_fields():
    schema = MeetingAnalysis.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"summary", "decisions", "qa", "issues", "actions"}


def test_briefing_keeps_note_sections_but_selects_only_next_actions():
    job = make_job()
    job.mode = "briefing"
    analysis = BriefingAnalysis.model_validate(
        {
            "summary": "新機能の説明会です。",
            "key_points": [{"title": "対象は社内利用", "detail": "試験利用は社内サポートに限ります。", "labels": [], "evidence": {"timestamp": 3.0, "quote": "社内サポートに限ります。"}}],
            "strengths": [],
            "qa": [{"question": "古いPDFは検索できますか？", "answer": None, "evidence": [{"timestamp": 4.0, "quote": "古いPDFは検索できますか？"}]}],
            "next_actions": [{"title": "PDFを確認する", "detail": "スキャンPDFで精度を試します。", "due_date": "2026-12-10", "labels": [], "evidence": {"timestamp": 5.0, "quote": "PDFで精度を試します。"}}],
        }
    )

    items = _flatten_analysis(job, analysis.model_dump())

    assert [item.kind for item in items] == ["key_point", "next_action", "qa"]
    assert [item.selected for item in items] == [False, True, False]

