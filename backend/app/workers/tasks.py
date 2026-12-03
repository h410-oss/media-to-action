import hashlib
import json
import logging
import uuid
from functools import wraps
from pathlib import Path

from celery import shared_task
from sqlalchemy import select
import redis

from backend.app.core.config import get_settings
from backend.app.core.database import SessionLocal
from backend.app.models.job import ActionItem, ItemStatus, Job, JobStatus
from backend.app.schemas.domain import Mode, NormalizedDocument
from backend.app.services.extraction.service import TransientExtractionError, extract_document
from backend.app.services.ingestion.normalizer import normalize_path, normalize_text
from backend.app.services.ingestion.transcribers import TransientTranscriptionError
from backend.app.services.job_state import transition_job
from backend.app.services.providers.base import ProviderError, TransientProviderError
from backend.app.services.providers.factory import get_destination_provider
from backend.app.services.validation.factory import get_analysis_validator

logger = logging.getLogger(__name__)


class _RedisJobLock:
    def __init__(self, client, lock) -> None:
        self.client = client
        self.lock = lock

    def release(self) -> None:
        try:
            self.lock.release()
        except redis.exceptions.LockError:
            logger.warning("Job lock lease already expired")
        finally:
            self.client.close()


def _acquire_job_lock(name: str, job_id: str) -> _RedisJobLock | None:
    client = redis.Redis.from_url(get_settings().celery_broker_url, socket_connect_timeout=3, socket_timeout=3)
    lock = client.lock(f"media-to-action:{name}:{job_id}", timeout=24 * 60 * 60)
    if not lock.acquire(blocking=False):
        client.close()
        return None
    return _RedisJobLock(client, lock)


def _with_job_lock(name: str):
    def decorate(function):
        @wraps(function)
        def wrapped(self, job_id: str, *args, **kwargs):
            try:
                lock = _acquire_job_lock(name, job_id)
            except redis.exceptions.RedisError as exc:
                retry_limit = max(10000, get_settings().worker_retry_limit)
                raise self.retry(exc=exc, countdown=min(2 ** self.request.retries, 60), max_retries=retry_limit)
            if lock is None:
                raise self.retry(
                    exc=RuntimeError(f"Another worker currently owns {name} for job {job_id}"),
                    countdown=5,
                    max_retries=10000,
                )
            try:
                return function(self, job_id, *args, **kwargs)
            finally:
                lock.release()

        return wrapped

    return decorate


def enqueue_process_job(job_id: str) -> None:
    process_job.apply_async(args=[job_id], task_id=f"media-to-action-process-{job_id}")


def enqueue_dispatch_job(job_id: str) -> None:
    dispatch_job.apply_async(args=[job_id], task_id=f"media-to-action-dispatch-{job_id}-{uuid.uuid4()}")


def _set_failed(job_id: str, message: str) -> None:
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if not job or job.status in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.PARTIAL_FAILED}:
            return
        try:
            transition_job(db, job, JobStatus.FAILED, "Failed")
        except ValueError:
            job.status = JobStatus.FAILED
            job.progress = "Failed"
        job.error_message = message[:4000]
        db.commit()


def _flatten_analysis(job: Job, analysis: dict) -> list[ActionItem]:
    if job.mode == Mode.MEETING.value:
        groups = (("decision", "decisions"), ("issue", "issues"), ("action", "actions"))
    else:
        groups = (("key_point", "key_points"), ("strength", "strengths"), ("next_action", "next_actions"))

    records: list[ActionItem] = []
    for kind, name in groups:
        for index, value in enumerate(analysis.get(name, [])):
            evidence = value["evidence"]
            item_id = str(uuid.uuid5(uuid.UUID(job.id), f"{kind}:{index}"))
            stable_fields = {
                "title": value["title"].strip(),
                "detail": value["detail"].strip(),
                "owner": value.get("owner"),
                "due_date": value.get("due_date"),
                "labels": sorted(set(value.get("labels", []))),
                "quote": evidence["quote"].strip(),
                "timestamp": evidence.get("timestamp"),
            }
            key_data = json.dumps(
                {"doc_id": job.doc_id, "item_id": item_id, **stable_fields},
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            records.append(
                ActionItem(
                    id=item_id,
                    job_id=job.id,
                    idempotency_key=hashlib.sha256(key_data.encode("utf-8")).hexdigest(),
                    kind=kind,
                    title=stable_fields["title"],
                    detail=stable_fields["detail"],
                    owner=stable_fields["owner"],
                    due_date=stable_fields["due_date"],
                    labels_json=json.dumps(stable_fields["labels"], ensure_ascii=False),
                    evidence_quote=stable_fields["quote"],
                    evidence_timestamp=stable_fields["timestamp"],
                    selected=kind in {"action", "next_action"},
                )
            )
    for index, value in enumerate(analysis.get("qa", [])):
        evidence = value.get("evidence", [])
        quotes = [entry["quote"].strip() for entry in evidence if entry.get("quote", "").strip()]
        if not quotes:
            continue
        timestamps = [entry.get("timestamp") for entry in evidence if entry.get("timestamp") is not None]
        question = value["question"].strip()
        answer = (value.get("answer") or "").strip()
        title = question
        detail = answer or "資料内に回答はありません。"
        key_data = json.dumps(
            {"doc_id": job.doc_id, "item_id": f"qa:{index}", "question": question, "answer": answer, "quotes": quotes},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        records.append(
            ActionItem(
                id=str(uuid.uuid5(uuid.UUID(job.id), f"qa:{index}")),
                job_id=job.id,
                idempotency_key=hashlib.sha256(key_data.encode("utf-8")).hexdigest(),
                kind="qa",
                title=title,
                detail=detail,
                labels_json="[]",
                evidence_quote="\n".join(quotes),
                evidence_timestamp=timestamps[0] if timestamps else None,
                selected=False,
            )
        )
    return records


@shared_task(bind=True, name="media_to_action.process_job", max_retries=5)
@_with_job_lock("process")
def process_job(self, job_id: str) -> dict[str, str]:
    try:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is None:
                return {"job_id": job_id, "status": "missing"}
            if job.status in {JobStatus.WAITING_REVIEW, JobStatus.DISPATCHING, JobStatus.COMPLETED, JobStatus.PARTIAL_FAILED}:
                return {"job_id": job_id, "status": job.status.value}
            if job.status == JobStatus.QUEUED:
                transition_job(db, job, JobStatus.NORMALIZING, "Normalizing input")
                db.commit()

            if not job.normalized_document_json:
                document = (
                    normalize_text(job.source_text or "", Mode(job.mode), job.filename, job.doc_id)
                    if job.source_text is not None
                    else normalize_path(Path(job.source_path or ""), Mode(job.mode), job.doc_id, job.filename)
                )
                job.normalized_document_json = document.model_dump_json()
                if not job.source_type or job.source_type == "unknown":
                    job.source_type = document.source_type.value
                job.progress = "Input normalized"
                db.commit()

            if job.status == JobStatus.NORMALIZING:
                transition_job(db, job, JobStatus.ANALYZING, "Extracting decisions and actions")
                db.commit()
            if job.status != JobStatus.ANALYZING:
                return {"job_id": job_id, "status": job.status.value}

            document = NormalizedDocument.model_validate_json(job.normalized_document_json)
            analysis_model = get_analysis_validator().validate(document, extract_document(document))
            analysis = analysis_model.model_dump()
            job.analysis_json = json.dumps(analysis, ensure_ascii=False)
            for item in _flatten_analysis(job, analysis):
                if db.get(ActionItem, item.id) is None:
                    db.add(item)
            transition_job(db, job, JobStatus.WAITING_REVIEW, "Waiting for human review")
            db.commit()
            return {"job_id": job_id, "status": job.status.value}
    except (TransientExtractionError, TransientTranscriptionError) as exc:
        settings = get_settings()
        if self.request.retries < settings.worker_retry_limit:
            raise self.retry(exc=exc, countdown=min(2 ** self.request.retries, 60))
        _set_failed(job_id, f"Transient provider retry limit reached: {exc}")
        return {"job_id": job_id, "status": JobStatus.FAILED.value}
    except Exception as exc:
        logger.exception("Job processing failed: %s", job_id)
        _set_failed(job_id, str(exc))
        return {"job_id": job_id, "status": JobStatus.FAILED.value}


@shared_task(bind=True, name="media_to_action.dispatch_job", max_retries=10000)
@_with_job_lock("dispatch")
def dispatch_job(self, job_id: str) -> dict[str, str]:
    provider = get_destination_provider()
    settings = get_settings()
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            return {"job_id": job_id, "status": "missing"}
        if job.status not in {JobStatus.DISPATCHING, JobStatus.PARTIAL_FAILED, JobStatus.FAILED}:
            return {"job_id": job_id, "status": job.status.value}

        items = list(db.scalars(select(ActionItem).where(ActionItem.job_id == job_id).order_by(ActionItem.created_at, ActionItem.id)))
        retry_item: ActionItem | None = None
        for item in items:
            if not item.selected:
                if item.status in {ItemStatus.PENDING, ItemStatus.DISPATCHING}:
                    item.status = ItemStatus.SKIPPED
                continue
            if item.status in {ItemStatus.CREATED, ItemStatus.SKIPPED}:
                continue
            if item.status == ItemStatus.FAILED and job.status == JobStatus.DISPATCHING:
                continue

            item.status = ItemStatus.DISPATCHING
            item.attempts += 1
            item.error_message = None
            db.commit()
            try:
                result = provider.publish(job, [item])[0]
                item.status = ItemStatus.CREATED
                item.issue_url = result.url
                item.issue_number = result.number
                item.error_message = None
                db.commit()
            except TransientProviderError as exc:
                item.error_message = str(exc)[:4000]
                if item.attempts < settings.worker_retry_limit:
                    retry_item = item
                    db.commit()
                    break
                item.status = ItemStatus.FAILED
                db.commit()
            except ProviderError as exc:
                item.status = ItemStatus.FAILED
                item.error_message = str(exc)[:4000]
                db.commit()
            except Exception as exc:
                logger.exception("Unexpected GitHub dispatch failure for item %s", item.id)
                item.status = ItemStatus.FAILED
                item.error_message = str(exc)[:4000]
                db.commit()

        if retry_item is not None:
            countdown = min(2 ** max(retry_item.attempts - 1, 0), 60)
            raise self.retry(exc=RuntimeError(retry_item.error_message), countdown=countdown)

        selected_items = [item for item in items if item.selected]
        failed = [item for item in selected_items if item.status == ItemStatus.FAILED]
        created = [item for item in selected_items if item.status == ItemStatus.CREATED]
        if failed and created:
            target, progress = JobStatus.PARTIAL_FAILED, "Some issues could not be created"
            job.error_message = f"{len(failed)} selected item(s) failed to publish"
        elif failed:
            target, progress = JobStatus.FAILED, "Issue creation failed"
            job.error_message = f"{len(failed)} selected item(s) failed to publish"
        else:
            target, progress = JobStatus.COMPLETED, "All selected items published"
            job.error_message = None
        transition_job(db, job, target, progress)
        db.commit()
        return {"job_id": job_id, "status": job.status.value}

