from sqlalchemy import func, select
from backend.app.core.config import Settings
from backend.app.core.database import SessionLocal
from backend.app.models.job import ActionItem, ItemStatus, Job, JobStatus


def test_text_submission_is_idempotent(client, monkeypatch):
    from backend.app.api import routes

    queued = []
    monkeypatch.setattr(routes, "enqueue_process_job", queued.append)
    body = {"text": "Decision: release Friday.", "mode": "meeting"}
    first = client.post("/jobs/text", json=body)
    second = client.post("/jobs/text", json=body)
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert len(queued) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 1


def test_file_submission_streams_upload_and_keeps_source_type(client, tmp_path, monkeypatch):
    from backend.app.api import routes

    settings = Settings(media_storage_dir=tmp_path, max_upload_bytes=1024)
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    response = client.post(
        "/jobs/upload",
        data={"mode": "briefing"},
        files={"file": ("talk.vtt", b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nWelcome.\n", "text/vtt")},
    )
    assert response.status_code == 202
    assert response.json()["source_type"] == "subtitle"
    assert response.json()["filename"] == "talk.vtt"
    assert list(tmp_path.glob("*.vtt"))


def test_review_edit_approve_and_failed_only_retry(client, db_session, monkeypatch):
    from backend.app.api import routes
    from tests.test_state_machine import make_job

    job = make_job(JobStatus.WAITING_REVIEW)
    item = ActionItem(
        id="review-item", job_id=job.id, idempotency_key="item-key", kind="action", title="Draft notes",
        detail="Draft the notes.", labels_json="[]", evidence_quote="I will draft notes.", selected=True,
        status=ItemStatus.PENDING,
    )
    db_session.add_all([job, item])
    db_session.commit()

    updated = client.patch(f"/jobs/{job.id}/items/{item.id}", json={"title": "Draft release notes", "owner": "Aki", "labels": ["release"]})
    assert updated.status_code == 200
    assert updated.json()["items"][0]["owner"] == "Aki"

    queued = []
    monkeypatch.setattr(routes, "enqueue_dispatch_job", queued.append)
    approved = client.post(f"/jobs/{job.id}/review/approve")
    assert approved.status_code == 202
    assert approved.json()["status"] == "DISPATCHING"
    assert queued == [job.id]
    duplicate_approval = client.post(f"/jobs/{job.id}/review/approve")
    assert duplicate_approval.status_code == 202
    assert queued == [job.id]

    with SessionLocal() as db:
        current = db.get(Job, job.id)
        current.status = JobStatus.PARTIAL_FAILED
        failed_item = db.get(ActionItem, item.id)
        failed_item.status = ItemStatus.FAILED
        failed_item.error_message = "rate limited"
        db.commit()
    retried = client.post(f"/jobs/{job.id}/retry-failed")
    assert retried.status_code == 202
    assert retried.json()["status"] == "DISPATCHING"
    assert retried.json()["items"][0]["status"] == "PENDING"
    assert queued[-1] == job.id


def test_markdown_endpoint_is_available_after_analysis(client, db_session):
    from tests.test_state_machine import make_job

    job = make_job(JobStatus.WAITING_REVIEW)
    job.analysis_json = "{}"
    item = ActionItem(
        id="markdown-item", job_id=job.id, idempotency_key="markdown-key", kind="decision", title="Ship Friday",
        detail="Release on Friday.", labels_json="[]", evidence_quote="We will ship Friday.", selected=True,
        status=ItemStatus.PENDING,
    )
    db_session.add_all([job, item])
    db_session.commit()
    response = client.get(f"/jobs/{job.id}/markdown")
    assert response.status_code == 200
    assert "We will ship Friday." in response.text
