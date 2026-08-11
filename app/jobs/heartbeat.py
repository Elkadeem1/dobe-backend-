"""Placeholder heartbeat job (Task 4R.0).

Proves the scheduler → job → structured-log pipeline works before any real
job (poller, collection, token refresh) is added.
"""

import logging

logger = logging.getLogger(__name__)


async def heartbeat_job() -> None:
    """Log a single structured heartbeat line. No other side effects."""
    logger.info("Heartbeat", extra={"job": "heartbeat", "status": "ok"})
