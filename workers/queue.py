import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from config.settings import settings

logger = logging.getLogger(__name__)


class JobStatus(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    COMPRESSING = "compressing"
    UPLOADING = "uploading"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Job:
    job_id: str
    user_id: int
    manga_url: str
    start_chapter: int
    end_chapter: int
    image_mode: str = "merged"
    status: JobStatus = JobStatus.QUEUED
    error_message: Optional[str] = None
    _cancelled: bool = field(default=False, repr=False)

    def cancel(self):
        self._cancelled = True

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled


class JobQueue:
    def __init__(self):
        self.queue: asyncio.Queue[Job] = asyncio.Queue()
        self.active_jobs: dict[str, Job] = {}
        self.user_job_counts: dict[int, int] = {}
        self._lock = asyncio.Lock()

    async def add_job(self, job: Job) -> bool:
        async with self._lock:
            active_count = sum(
                1 for j in self.active_jobs.values()
                if j.user_id == job.user_id and j.status not in (
                    JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED
                )
            )
            if active_count >= settings.MAX_ACTIVE_JOBS_PER_USER:
                logger.warning(f"User {job.user_id} already has {active_count} active jobs")
                return False

            queued_count = sum(
                1 for j in self.active_jobs.values()
                if j.user_id == job.user_id and j.status == JobStatus.QUEUED
            )
            if queued_count >= settings.MAX_QUEUE_SIZE_PER_USER:
                logger.warning(f"User {job.user_id} queue is full ({queued_count} queued)")
                return False

            self.active_jobs[job.job_id] = job
            await self.queue.put(job)
            logger.info(f"Job {job.job_id} added to queue for user {job.user_id}")
            return True

    async def get_next_job(self) -> Optional[Job]:
        try:
            job = await asyncio.wait_for(self.queue.get(), timeout=1.0)
            return job
        except asyncio.TimeoutError:
            return None

    def update_job_status(self, job_id: str, status: JobStatus, error: Optional[str] = None):
        if job_id in self.active_jobs:
            self.active_jobs[job_id].status = status
            if error:
                self.active_jobs[job_id].error_message = error

    def cancel_job(self, job_id: str) -> bool:
        if job_id in self.active_jobs:
            job = self.active_jobs[job_id]
            if job.status in (JobStatus.QUEUED, JobStatus.DOWNLOADING, JobStatus.PROCESSING):
                job.cancel()
                job.status = JobStatus.CANCELLED
                logger.info(f"Job {job_id} cancelled")
                return True
        return False

    def remove_job(self, job_id: str):
        self.active_jobs.pop(job_id, None)

    def get_user_jobs(self, user_id: int) -> list[Job]:
        return [
            j for j in self.active_jobs.values()
            if j.user_id == user_id
        ]

    def get_active_job_count(self, user_id: int) -> int:
        return sum(
            1 for j in self.active_jobs.values()
            if j.user_id == user_id and j.status not in (
                JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED
            )
        )

    def task_done(self):
        self.queue.task_done()
