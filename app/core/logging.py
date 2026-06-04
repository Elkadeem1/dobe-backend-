import logging
import sys
from typing import Any

from pythonjsonlogger import json as jsonlogger

from app.core.config import settings


def setup_logging() -> None:
    """Configure structured JSON logging to stdout."""

    logger = logging.getLogger()
    logger.setLevel(settings.LOG_LEVEL.upper())

    # Remove existing handlers
    logger.handlers.clear()

    # Create stdout handler
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(settings.LOG_LEVEL.upper())

    # JSON formatter
    formatter = jsonlogger.JsonFormatter(
        fmt="%(asctime)s %(name)s %(levelname)s %(message)s",
        rename_fields={
            "asctime": "timestamp",
            "name": "logger",
            "levelname": "level",
        },
    )
    handler.setFormatter(formatter)

    logger.addHandler(handler)

    # Log startup info
    logger.info(
        "Logging configured",
        extra={"env": settings.APP_ENV, "log_level": settings.LOG_LEVEL},
    )
