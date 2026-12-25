import json
import logging
import os
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from internal.config.logging_config import EventFormatter, configure_logging


class LoggingTests(TestCase):
    def test_level_filters_debug_and_formats_events(self):
        script = """
import logging
from internal.config.logging_config import configure_logging, log_event
configure_logging("test-worker")
logger = logging.getLogger("internal.test")
log_event(logger, logging.INFO, "matching_result_published", match_count=5)
log_event(logger, logging.DEBUG, "stage_completed", stage="recognize")
logging.getLogger("third_party").warning("private-url")
"""
        for level, events in (
            ("INFO", ["matching_result_published", "dependency_log"]),
            (
                "DEBUG",
                ["matching_result_published", "stage_completed", "dependency_log"],
            ),
            ("WARNING", ["dependency_log"]),
        ):
            with self.subTest(level=level):
                result = subprocess.run(
                    [sys.executable, "-c", script],
                    env={**os.environ, "LOG_LEVEL": level, "LOG_FORMAT": "json"},
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                )
                self.assertNotIn("private-url", result.stderr)
                records = [json.loads(line) for line in result.stderr.splitlines()]
                self.assertEqual([record["event"] for record in records], events)
                self.assertTrue(
                    all(record["service"] == "test-worker" for record in records)
                )

    def test_text_format(self):
        record = logging.LogRecord(
            "internal", logging.INFO, "", 0, "worker_ready", (), None
        )
        record.event_fields = {}  # type: ignore[attr-defined]
        result = EventFormatter("test-worker", "text").format(record)
        self.assertIn('level="INFO"', result)
        self.assertIn('event="worker_ready"', result)

    def test_unknown_level_or_format_is_rejected(self):
        for key in ("LOG_LEVEL", "LOG_FORMAT"):
            with self.subTest(key=key), patch.dict(os.environ, {key: "unknown"}):
                with self.assertRaisesRegex(ValueError, key):
                    configure_logging("test-worker")
