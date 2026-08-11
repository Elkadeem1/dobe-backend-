"""Tests for the heartbeat placeholder job (called directly, no scheduler)."""

import asyncio
import logging

from app.jobs.heartbeat import heartbeat_job


def test_heartbeat_job_logs_single_structured_info_line(caplog):
    with caplog.at_level(logging.INFO, logger="app.jobs.heartbeat"):
        asyncio.run(heartbeat_job())

    records = [r for r in caplog.records if r.name == "app.jobs.heartbeat"]
    assert len(records) == 1
    record = records[0]
    assert record.levelno == logging.INFO
    assert record.job == "heartbeat"
    assert record.status == "ok"
