from backend.app.models.job import ActionItem, ItemStatus, Job, JobStatus
from backend.app.schemas.analysis import MeetingAnalysis
from backend.app.schemas.domain import Mode, NormalizedDocument, Segment, SourceType
from backend.app.services.providers.base import DestinationResult, ProviderError
from backend.app.services.validation.identity import IdentityAnalysisValidator
from backend.app.workers import tasks
from tests.test_state_machine import make_job


def meeting_analysis():
    return MeetingAnalysis.model_validate(
        {
            "summary": "The team agreed on the release plan.",
            "decisions": [{"title": "Ship Friday", "detail": "Release on Friday", "labels": ["release"], "evidence": {"timestamp": 10.0, "quote": "Let's ship on Friday."}}],
            "qa": [{"question": "Is the test complete?", "answer": "Aki will confirm it.", "evidence": [{"timestamp": 18.0, "quote": "Is the test complete?"}, {"timestamp": 19.0, "quote": "Aki will confirm it."}]}],
            "issues": [],
            "actions": [{"title": "Draft release notes", "detail": "Prepare the release notes", "owner": "Aki", "due_date": None, "labels": ["docs"], "evidence": {"timestamp": 20.0, "quote": "Aki will draft the release notes."}}],
        }
    )


def test_process_job_normalizes_analyzes_and_waits_for_review(db_session, monkeypatch):
    job = make_job()
    db_session.add(job)
    db_session.commit()

    def fake_normalize(text, mode, filename, doc_id):
        return NormalizedDocument(
            doc_id=doc_id,
            source_type=SourceType.TEXT,
            mode=Mode(mode),
            raw_text=text,
            segments=[Segment(id="text-00000", timestamp=None, speaker=None, text=text)],
            metadata={"filename": filename},
        )

    monkeypatch.setattr(tasks, "normalize_text", fake_normalize)
    monkeypatch.setattr(tasks, "extract_document", lambda _document: meeting_analysis())
    monkeypatch.setattr(tasks, "get_analysis_validator", lambda: IdentityAnalysisValidator())
    monkeypatch.setattr(tasks, "_acquire_job_lock", lambda *_args: FakeLock())
    result = tasks.process_job.run(job.id)

    db_session.expire_all()
    persisted = db_session.get(Job, job.id)
    assert result["status"] == "WAITING_REVIEW"
    assert persisted.status == JobStatus.WAITING_REVIEW
    assert persisted.normalized_document_json
    assert len(persisted.items) == 3
    assert all(item.status == ItemStatus.PENDING for item in persisted.items)
    selected_by_kind = {item.kind: item.selected for item in persisted.items}
    assert selected_by_kind == {"decision": False, "action": True, "qa": False}


def test_dispatch_job_marks_completed_and_skips_unselected(db_session, monkeypatch):
    job = make_job(JobStatus.DISPATCHING)
    chosen = ActionItem(
        id="chosen", job_id=job.id, idempotency_key="key-chosen", kind="action", title="Draft notes",
        detail="Prepare them", labels_json="[]", evidence_quote="I will draft notes", selected=True, status=ItemStatus.PENDING,
    )
    skipped = ActionItem(
        id="skipped", job_id=job.id, idempotency_key="key-skipped", kind="action", title="Book room",
        detail="Book it", labels_json="[]", evidence_quote="We could book a room", selected=False, status=ItemStatus.PENDING,
    )
    db_session.add_all([job, chosen, skipped])
    db_session.commit()

    class FakeProvider:
        def publish(self, job_value, items):
            assert job_value.id == job.id
            return [DestinationResult(item_id=items[0].id, url="https://github.test/issues/1", number=1)]

    monkeypatch.setattr(tasks, "get_destination_provider", lambda: FakeProvider())
    monkeypatch.setattr(tasks, "_acquire_job_lock", lambda *_args: FakeLock())
    result = tasks.dispatch_job.run(job.id)
    db_session.expire_all()
    persisted = db_session.get(Job, job.id)
    assert result["status"] == "COMPLETED"
    assert persisted.status == JobStatus.COMPLETED
    assert db_session.get(ActionItem, chosen.id).issue_number == 1
    assert db_session.get(ActionItem, skipped.id).status == ItemStatus.SKIPPED


def test_dispatch_job_reports_partial_failure(db_session, monkeypatch):
    job = make_job(JobStatus.DISPATCHING)
    success = ActionItem(
        id="success", job_id=job.id, idempotency_key="key-success", kind="action", title="One",
        detail="Do one", labels_json="[]", evidence_quote="one", selected=True, status=ItemStatus.PENDING,
    )
    failure = ActionItem(
        id="failure", job_id=job.id, idempotency_key="key-failure", kind="action", title="Two",
        detail="Do two", labels_json="[]", evidence_quote="two", selected=True, status=ItemStatus.PENDING,
    )
    db_session.add_all([job, success, failure])
    db_session.commit()

    class PartialProvider:
        def publish(self, job_value, items):
            if items[0].id == failure.id:
                raise ProviderError("invalid label")
            return [DestinationResult(item_id=items[0].id, url="https://github.test/issues/1", number=1)]

    monkeypatch.setattr(tasks, "get_destination_provider", lambda: PartialProvider())
    monkeypatch.setattr(tasks, "_acquire_job_lock", lambda *_args: FakeLock())
    result = tasks.dispatch_job.run(job.id)
    db_session.expire_all()
    assert result["status"] == "PARTIAL_FAILED"
    assert db_session.get(Job, job.id).status == JobStatus.PARTIAL_FAILED


class FakeLock:
    def release(self):
        pass

