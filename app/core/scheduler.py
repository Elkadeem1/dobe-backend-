"""APScheduler wiring for in-process background jobs (Decision #031).

The AsyncIOScheduler singleton is created here but NOT started at import
time — app.main starts it inside the lifespan when JOBS_ENABLED is true.
Event listeners are attached once, at module load, so repeated lifespan
cycles (tests) don't stack duplicate listeners.
"""

import logging
import uuid

from apscheduler.events import (
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MISSED,
    JobExecutionEvent,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.config import settings
from app.jobs.heartbeat import heartbeat_job
from app.jobs.poller import poll_fb_comments

logger = logging.getLogger(__name__)


def register_jobs(scheduler: AsyncIOScheduler) -> None:
    """Register all background jobs on the given scheduler.

    Every job gets max_instances=1 and coalesce=True (Decision #031: a slow
    run skips the next tick instead of stacking). replace_existing=True makes
    registration idempotent across repeated lifespan startups.
    """
    scheduler.add_job(
        heartbeat_job,
        trigger="interval",
        seconds=settings.HEARTBEAT_INTERVAL_SECONDS,
        id="heartbeat",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        poll_fb_comments,
        trigger="interval",
        seconds=settings.POLL_INTERVAL_SECONDS,
        id="poll_fb_comments",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )


def _on_job_executed(event: JobExecutionEvent) -> None:
    logger.info(
        "Job executed",
        extra={"job_id": event.job_id, "event": "job_executed"},
    )


def _on_job_error(event: JobExecutionEvent) -> None:
    error_id = str(uuid.uuid4())
    logger.error(
        "Job raised an exception",
        extra={
            "job_id": event.job_id,
            "event": "job_error",
            "error_id": error_id,
            "error": str(event.exception),
        },
        exc_info=event.exception,
    )


def _on_job_missed(event: JobExecutionEvent) -> None:
    logger.warning(
        "Job missed its scheduled run time",
        extra={"job_id": event.job_id, "event": "job_missed"},
    )


def attach_listeners(scheduler: AsyncIOScheduler) -> None:
    """Attach structured-logging listeners for job lifecycle events (Rule #11)."""
    scheduler.add_listener(_on_job_executed, EVENT_JOB_EXECUTED)
    scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
    scheduler.add_listener(_on_job_missed, EVENT_JOB_MISSED)


scheduler = AsyncIOScheduler()
attach_listeners(scheduler)
