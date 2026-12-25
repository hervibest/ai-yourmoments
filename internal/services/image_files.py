import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import requests  # type: ignore[import-untyped]
from PIL import Image, UnidentifiedImageError


from internal.config.logging_config import track_stage

logger = logging.getLogger(__name__)


class InvalidJob(ValueError):
    """A job that cannot succeed with its current input."""


def validate_id(value: str) -> None:
    if (
        not isinstance(value, str)
        or value in {"", ".", ".."}
        or not value.isascii()
        or len(value) > 50
        or any(not (char.isalnum() or char in "._-") for char in value)
    ):
        raise InvalidJob("Invalid identifier")


def validate_filename(value: str) -> None:
    if (
        not isinstance(value, str)
        or value in {"", ".", ".."}
        or "/" in value
        or "\\" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise InvalidJob("Invalid filename")


class ImageFiles:
    def __init__(self, allowed_hosts: frozenset[str], max_bytes: int, max_pixels: int):
        self.allowed_hosts = allowed_hosts
        self.max_bytes = max_bytes
        self.max_pixels = max_pixels

    def validate_url(self, url: str) -> None:
        if not isinstance(url, str):
            raise InvalidJob("Invalid image URL")
        try:
            parsed = urlsplit(url)
            host = parsed.hostname
            parsed.port
        except ValueError as error:
            raise InvalidJob("Invalid image URL") from error
        if (
            parsed.scheme not in {"http", "https"}
            or not host
            or parsed.username is not None
        ):
            raise InvalidJob("Invalid image URL")
        if self.allowed_hosts and host not in self.allowed_hosts:
            raise InvalidJob("Image host outside configured origins")

    @contextmanager
    def download(self, url: str) -> Iterator[Path]:
        self.validate_url(url)
        with TemporaryDirectory(prefix="yourmoments-") as directory:
            path = Path(directory) / "input.jpg"
            with track_stage(logger, "download"):
                with requests.get(
                    url,
                    stream=True,
                    timeout=(5, 30),
                    allow_redirects=not self.allowed_hosts,
                ) as response:
                    response.raise_for_status()
                    if response.status_code != 200:
                        raise InvalidJob("Expected an image response")
                    size = 0
                    with path.open("wb") as output:
                        for chunk in response.iter_content(64 * 1024):
                            size += len(chunk)
                            if size > self.max_bytes:
                                raise InvalidJob("Image exceeds byte limit")
                            output.write(chunk)
                try:
                    with Image.open(path) as image:
                        if image.width * image.height > self.max_pixels:
                            raise InvalidJob("Image exceeds pixel limit")
                except (UnidentifiedImageError, Image.DecompressionBombError) as error:
                    raise InvalidJob("Unreadable or oversized image") from error
            yield path
