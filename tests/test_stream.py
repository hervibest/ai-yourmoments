from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from app_main.worker.main import AISubscriber
from nats.js.errors import NotFoundError


SUBJECTS = ["AI.PHOTO.PROCESS", "AI.FACECAM.PROCESS", "AI.BULK_PHOTO.PROCESS"]


class StreamTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.js = AsyncMock()
        self.subscriber = AISubscriber(None, self.js, None)
        self.subscriber.max_retries = 1
        self.subscriber.retry_delay = 0

    async def test_mismatch_preserves_stream(self):
        self.js.stream_info.return_value = SimpleNamespace(
            config=SimpleNamespace(subjects=SUBJECTS + ["EXTRA"])
        )
        self.assertFalse(await self.subscriber._ensure_stream_exists())
        self.js.delete_stream.assert_not_called()
        self.js.update_stream.assert_not_called()
        self.js.add_stream.assert_not_called()

    async def test_matching_stream_is_preserved(self):
        self.js.stream_info.return_value = SimpleNamespace(
            config=SimpleNamespace(subjects=list(reversed(SUBJECTS)))
        )
        self.assertTrue(await self.subscriber._ensure_stream_exists())
        self.js.add_stream.assert_not_called()

    async def test_missing_stream_is_created(self):
        self.js.stream_info.side_effect = NotFoundError()
        self.assertTrue(await self.subscriber._ensure_stream_exists())
        self.assertEqual(self.js.add_stream.call_args.kwargs["subjects"], SUBJECTS)

    async def test_denied_lookup_does_not_create(self):
        self.js.stream_info.side_effect = PermissionError()
        self.assertFalse(await self.subscriber._ensure_stream_exists())
        self.js.add_stream.assert_not_called()
