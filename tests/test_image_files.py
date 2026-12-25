import io
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from internal.services.image_files import (
    ImageFiles,
    InvalidJob,
    validate_filename,
    validate_id,
)


class ImageTests(TestCase):
    def setUp(self):
        self.files = ImageFiles(
            frozenset({"images.example"}), max_bytes=1024, max_pixels=16
        )
        self.url = "https://images.example/image"
        image = io.BytesIO()
        Image.new("RGB", (4, 4)).save(image, format="PNG")
        self.content = image.getvalue()

    @patch("internal.services.image_files.requests.get")
    def test_cleanup_and_distinct_paths(self, get):
        response = Mock(status_code=200)
        response.iter_content.return_value = [self.content]
        get.return_value = nullcontext(response)
        with self.assertRaises(RuntimeError):
            with (
                self.files.download(self.url) as first,
                self.files.download(self.url) as second,
            ):
                self.assertNotEqual(first, second)
                self.assertEqual(first.read_bytes(), self.content)
                raise RuntimeError
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    @patch("internal.services.image_files.requests.get")
    def test_bad_host_is_rejected_before_request(self, get):
        with (
            self.assertRaises(InvalidJob),
            self.files.download("https://other.example/image"),
        ):
            self.fail("Downloaded forbidden image")
        get.assert_not_called()

    @patch("internal.services.image_files.requests.get")
    def test_redirect_oversized_and_unreadable_responses(self, get):
        for status, content, pixels in (
            (302, b"", 16),
            (200, b"x" * 1025, 16),
            (200, b"invalid", 16),
            (200, self.content, 15),
        ):
            with self.subTest(status=status, length=len(content), pixels=pixels):
                files = ImageFiles(self.files.allowed_hosts, 1024, pixels)
                response = Mock(status_code=status)
                response.iter_content.return_value = [content]
                get.return_value = nullcontext(response)
                with self.assertRaises(InvalidJob), files.download(self.url):
                    self.fail("Accepted invalid response")

    def test_rejects_invalid_identifiers_and_filenames(self):
        for validate, value in (
            (validate_id, "../photo"),
            (validate_id, 'creator"'),
            (validate_filename, "../photo.jpg"),
            (validate_filename, "image\n.jpg"),
        ):
            with self.subTest(value=repr(value)), self.assertRaises(InvalidJob):
                validate(value)
