from sqlalchemy.orm import Session

from backend.app.models.job import Job, JobStatus


ALLOWED_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.QUEUED: {JobStatus.NORMALIZING, JobStatus.FAILED},
    JobStatus.NORMALIZING: {JobStatus.ANALYZING, JobStatus.FAILED},
    JobStatus.ANALYZING: {JobStatus.WAITING_REVIEW, JobStatus.FAILED},
    JobStatus.WAITING_REVIEW: {JobStatus.DISPATCHING},
    JobStatus.DISPATCHING: {JobStatus.COMPLETED, JobStatus.PARTIAL_FAILED, JobStatus.FAILED},
    JobStatus.PARTIAL_FAILED: {JobStatus.DISPATCHING},
    JobStatus.FAILED: {JobStatus.DISPATCHING},
    JobStatus.COMPLETED: set(),
}


class InvalidJobTransition(ValueError):
    pass


def transition_job(db: Session, job: Job, target: JobStatus, progress: str | None = None) -> None:
    if job.status == target:
        if progress:
            job.progress = progress
        db.add(job)
        return
    if target not in ALLOWED_TRANSITIONS[job.status]:
        raise InvalidJobTransition(f"Cannot transition job from {job.status.value} to {target.value}")
    job.status = target
    if progress:
        job.progress = progress
    job.error_message = None if target not in {JobStatus.FAILED, JobStatus.PARTIAL_FAILED} else job.error_message
    db.add(job)
