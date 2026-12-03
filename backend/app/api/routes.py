import hashlib
import json
import logging
import os
from pathlib import Path, PureWindowsPath
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.models.job import ActionItem, ItemStatus, Job, JobStatus
from backend.app.schemas.api import ActionItemResponse, ItemPatch, JobResponse, TextJobCreate
from backend.app.schemas.domain import Mode
from backend.app.services.ingestion.normalizer import content_hash
from backend.app.services.job_state import InvalidJobTransition, transition_job
from backend.app.services.providers.markdown import MarkdownExportProvider
from backend.app.workers.tasks import enqueue_dispatch_job, enqueue_process_job

logger = logging.getLogger(__name__)
router = APIRouter()
ALLOWED_EXTENSIONS = {
    ".mp4", ".mov", ".webm", ".mp3", ".wav", ".m4a", ".txt", ".md", ".pdf", ".vtt", ".srt"
}


def _job_key(doc_id: str, mode: str) -> str:
    return hashlib.sha256(f"{doc_id}:{mode}:phase1".encode("utf-8")).hexdigest()


def _labels(item: ActionItem) -> list[str]:
    try:
        return json.loads(item.labels_json)
    except json.JSONDecodeError:
        return []


def _job_response(job: Job) -> JobResponse:
    items = [
        ActionItemResponse(
            id=item.id,
            kind=item.kind,
            title=item.title,
            detail=item.detail,
            owner=item.owner,
            due_date=item.due_date,
            labels=_labels(item),
            evidence_quote=item.evidence_quote,
            evidence_timestamp=item.evidence_timestamp,
            selected=item.selected,
            status=item.status,
            issue_url=item.issue_url,
            issue_number=item.issue_number,
            error_message=item.error_message,
            attempts=item.attempts,
        )
        for item in job.items
    ]
    return JobResponse(
        id=job.id,
        doc_id=job.doc_id,
        mode=job.mode,
        source_type=job.source_type,
        filename=job.filename,
        status=job.status,
        progress=job.progress,
        error_message=job.error_message,
        created_at=job.created_at,
        updated_at=job.updated_at,
        items=items,
    )


def _safe_filename(filename: str | None) -> str:
    raw = filename or "upload.bin"
    return Path(PureWindowsPath(raw).name).name[:255] or "upload.bin"


def _create_job(
    db: Session,
    *,
    mode: str,
    source_type: str,
    doc_id: str,
    filename: str | None,
    source_text: str | None = None,
    source_path: str | None = None,
) -> tuple[Job, bool]:
    key = _job_key(doc_id, mode)
    existing = db.scalar(select(Job).where(Job.idempotency_key == key))
    if existing:
        return existing, False
    job = Job(
        id=str(uuid4()),
        idempotency_key=key,
        doc_id=doc_id,
        mode=mode,
        source_type=source_type,
        filename=filename,
        source_text=source_text,
        source_path=source_path,
        status=JobStatus.QUEUED,
        progress="Queued",
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Job).where(Job.idempotency_key == key))
        if existing:
            return existing, False
        raise
    db.refresh(job)
    return job, True


def _enqueue_processing(job: Job, db: Session) -> None:
    try:
        enqueue_process_job(job.id)
        job.error_message = None
        job.progress = "Queued"
        db.commit()
    except Exception as exc:
        logger.exception("Could not enqueue job %s", job.id)
        job.error_message = f"Could not enqueue job; check Redis and retry: {exc}"[:4000]
        job.progress = "Queue unavailable"
        db.commit()


def _updated_item_key(job: Job, item: ActionItem) -> str:
    value = json.dumps(
        {
            "doc_id": job.doc_id,
            "item_id": item.id,
            "kind": item.kind,
            "title": item.title,
            "detail": item.detail,
            "owner": item.owner,
            "due_date": item.due_date,
            "labels": sorted(_labels(item)),
            "quote": item.evidence_quote,
            "timestamp": item.evidence_timestamp,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@router.post("/jobs/text", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
def submit_text(payload: TextJobCreate, db: Session = Depends(get_db)) -> JobResponse:
    mode = Mode(payload.mode).value
    doc_id = content_hash(payload.text)
    job, created = _create_job(
        db,
        mode=mode,
        source_type="text",
        doc_id=doc_id,
        filename=payload.filename,
        source_text=payload.text,
    )
    if created:
        _enqueue_processing(job, db)
    return _job_response(job)


@router.post("/jobs/upload", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
async def submit_file(
    mode: str = Form(..., pattern="^(meeting|briefing)$"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> JobResponse:
    settings = get_settings()
    filename = _safe_filename(file.filename)
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Unsupported file extension: {extension or '(none)'}")

    storage = settings.media_storage_dir
    storage.mkdir(parents=True, exist_ok=True)
    temporary = storage / f"{uuid4()}.upload"
    digest = hashlib.sha256()
    total = 0
    try:
        with temporary.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > settings.max_upload_bytes:
                    raise HTTPException(status_code=413, detail="Upload exceeds MAX_UPLOAD_BYTES")
                digest.update(chunk)
                output.write(chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        doc_id = digest.hexdigest()
        final_path = storage / f"{doc_id}{extension}"
        if final_path.exists():
            temporary.unlink(missing_ok=True)
        else:
            os.replace(temporary, final_path)
        source_type = "video" if extension in {".mp4", ".mov", ".webm"} else "audio" if extension in {".mp3", ".wav", ".m4a"} else "pdf" if extension == ".pdf" else "subtitle" if extension in {".vtt", ".srt"} else "text"
        job, created = _create_job(
            db,
            mode=Mode(mode).value,
            source_type=source_type,
            doc_id=doc_id,
            filename=filename,
            source_path=str(final_path),
        )
        if not created and job.source_path != str(final_path):
            final_path.unlink(missing_ok=True)
        if created:
            _enqueue_processing(job, db)
        return _job_response(job)
    finally:
        temporary.unlink(missing_ok=True)
        await file.close()


@router.get("/jobs", response_model=list[JobResponse])
def list_jobs(limit: int = 50, db: Session = Depends(get_db)) -> list[JobResponse]:
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    jobs = db.scalars(select(Job).order_by(Job.created_at.desc()).limit(limit)).all()
    return [_job_response(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str, db: Session = Depends(get_db)) -> JobResponse:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_response(job)


@router.post("/jobs/{job_id}/enqueue", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
def requeue_processing(job_id: str, db: Session = Depends(get_db)) -> JobResponse:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.QUEUED:
        raise HTTPException(status_code=409, detail="Only queued jobs can be re-enqueued")
    if job.error_message:
        _enqueue_processing(job, db)
    return _job_response(job)


@router.patch("/jobs/{job_id}/items/{item_id}", response_model=JobResponse)
def update_review_item(job_id: str, item_id: str, patch: ItemPatch, db: Session = Depends(get_db)) -> JobResponse:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.WAITING_REVIEW:
        raise HTTPException(status_code=409, detail="Items can only be edited while the job is waiting for review")
    item = db.get(ActionItem, item_id)
    if not item or item.job_id != job_id:
        raise HTTPException(status_code=404, detail="Action item not found")
    for field in patch.model_fields_set:
        value = getattr(patch, field)
        if field == "labels":
            item.labels_json = json.dumps(value or [], ensure_ascii=False)
        else:
            setattr(item, field, value)
    item.idempotency_key = _updated_item_key(job, item)
    db.commit()
    db.refresh(job)
    return _job_response(job)


@router.post("/jobs/{job_id}/review/approve", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
def approve_review(job_id: str, db: Session = Depends(get_db)) -> JobResponse:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status == JobStatus.WAITING_REVIEW:
        for item in job.items:
            if not item.selected and item.status == ItemStatus.PENDING:
                item.status = ItemStatus.SKIPPED
        try:
            transition_job(db, job, JobStatus.DISPATCHING, "Publishing selected items")
        except InvalidJobTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        db.commit()
    elif job.status == JobStatus.DISPATCHING and not job.error_message:
        return _job_response(job)
    elif job.status != JobStatus.DISPATCHING:
        raise HTTPException(status_code=409, detail="Job is not waiting for review")
    try:
        enqueue_dispatch_job(job.id)
        job.error_message = None
        db.commit()
    except Exception as exc:
        job.error_message = f"Could not enqueue dispatch; retry approval after checking Redis: {exc}"[:4000]
        db.commit()
    return _job_response(job)


@router.post("/jobs/{job_id}/retry-failed", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
def retry_failed_items(job_id: str, db: Session = Depends(get_db)) -> JobResponse:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in {JobStatus.PARTIAL_FAILED, JobStatus.FAILED}:
        raise HTTPException(status_code=409, detail="Job has no completed dispatch failure to retry")
    failed_items = [item for item in job.items if item.selected and item.status == ItemStatus.FAILED]
    if not failed_items:
        raise HTTPException(status_code=409, detail="No failed selected items are available for retry")
    for item in failed_items:
        item.status = ItemStatus.PENDING
        item.attempts = 0
        item.error_message = None
    transition_job(db, job, JobStatus.DISPATCHING, "Retrying failed items")
    job.error_message = None
    db.commit()
    try:
        enqueue_dispatch_job(job.id)
    except Exception as exc:
        job.error_message = f"Could not enqueue retry; retry the request after checking Redis: {exc}"[:4000]
        db.commit()
    return _job_response(job)


@router.get("/jobs/{job_id}/markdown", response_class=PlainTextResponse)
def download_markdown(job_id: str, db: Session = Depends(get_db)) -> PlainTextResponse:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.analysis_json:
        raise HTTPException(status_code=409, detail="Markdown is available after analysis")
    markdown = MarkdownExportProvider().render(job)
    filename = Path(job.filename or f"{job.id}.md").stem + "-actions.md"
    return PlainTextResponse(
        markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
