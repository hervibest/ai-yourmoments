import json
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from time import monotonic

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class EventFormatter(logging.Formatter):
    def __init__(self, service: str, output_format: str = "json"):
        super().__init__()
        self.service = service
        self.output_format = output_format

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
        }
        # Dependency messages can contain URLs, credentials or exception text.
        if hasattr(record, "event_fields"):
            data.update({"event": record.getMessage(), **record.event_fields})
        else:
            data["event"] = "dependency_log"
        if self.output_format == "text":
            return " ".join(f"{key}={json.dumps(value)}" for key, value in data.items())
        return json.dumps(data, separators=(",", ":"))


def configure_logging(service: str) -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    output_format = os.getenv("LOG_FORMAT", "json").lower()
    if level not in LEVELS:
        raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
    if output_format not in {"json", "text"}:
        raise ValueError("LOG_FORMAT must be json or text")

    handler = logging.StreamHandler()
    handler.setFormatter(EventFormatter(service, output_format))
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    for name in ("__main__", "app_main", "internal"):
        logging.getLogger(name).setLevel(level)


def log_event(logger: logging.Logger, level: int, event: str, **fields) -> None:
    if logger.isEnabledFor(level):
        if job := correlation_id.get():
            fields["correlation_id"] = job
        logger.log(level, event, extra={"event_fields": fields}, stacklevel=2)


@contextmanager
def track_stage(logger: logging.Logger, stage: str) -> Iterator[None]:
    started = monotonic()
    try:
        yield
    except Exception as error:
        log_event(
            logger,
            logging.DEBUG,
            "stage_failed",
            stage=stage,
            error_type=type(error).__name__,
            duration_ms=round((monotonic() - started) * 1000),
        )
        raise
    else:
        log_event(
            logger,
            logging.DEBUG,
            "stage_completed",
            stage=stage,
            duration_ms=round((monotonic() - started) * 1000),
        )
