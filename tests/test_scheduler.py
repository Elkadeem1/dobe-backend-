"""Tests for the APScheduler lifespan wiring (Task 4R.0 / Decision #031).

TestClient is used as a context manager so the lifespan actually runs.
"""

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.scheduler import scheduler
from app.main import app


def test_jobs_disabled_lifespan_starts_and_stops_without_scheduler(monkeypatch):
    monkeypatch.setattr(settings, "JOBS_ENABLED", False)

    with TestClient(app) as client:
        assert scheduler.running is False
        assert client.get("/health").status_code == 200

    assert scheduler.running is False


def test_jobs_enabled_scheduler_starts_with_heartbeat_registered(monkeypatch):
    monkeypatch.setattr(settings, "JOBS_ENABLED", True)

    with TestClient(app):
        assert scheduler.running is True
        job = scheduler.get_job("heartbeat")
        assert job is not None
        assert job.max_instances == 1
        assert job.coalesce is True

    # lifespan shutdown stopped it cleanly
    assert scheduler.running is False


def test_jobs_enabled_scheduler_registers_fb_poller(monkeypatch):
    monkeypatch.setattr(settings, "JOBS_ENABLED", True)

    with TestClient(app):
        job = scheduler.get_job("poll_fb_comments")
        assert job is not None
        assert job.max_instances == 1
        assert job.coalesce is True

    assert scheduler.running is False
