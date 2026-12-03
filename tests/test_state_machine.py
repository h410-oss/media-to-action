import hashlib
import json
from uuid import uuid4

import pytest

from backend.app.models.job import Job, JobStatus
from backend.app.schemas.analysis import MeetingAnalysis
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
            "decisions": [{"title": "Ship Friday", "detail": "Release on Friday", "labels": ["release"], "evidence": {"timestamp": 10.0, "quote": "Let's ship on Friday."}}],
            "issues": [],
            "actions": [],
        }
    )
    first = _flatten_analysis(job, analysis.model_dump())
    second = _flatten_analysis(job, analysis.model_dump())
    assert first[0].id == second[0].id
    assert first[0].idempotency_key == second[0].idempotency_key


def test_analysis_schema_contains_no_untyped_extra_fields():
    schema = MeetingAnalysis.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"decisions", "issues", "actions"}
