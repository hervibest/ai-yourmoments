import asyncio
import contextlib
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock

import numpy as np

from app_main.worker.main import AISubscriber
from internal.config.logging_config import EventFormatter
from internal.delivery.grpc.ai_handler import AIHandler
from internal.model.ai_model import AIBulkPhoto, AIPhoto
from internal.pb import ai_pb2
from internal.services.image_files import InvalidJob
from internal.usecase.ai_usecase import AIUseCase
from internal.usecase.results import SCORE_BOUNDS, get_similarity_level


class WorkflowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.recognizer = Mock()
        self.repository = Mock()
        self.storage = Mock()
        self.publish = AsyncMock()
        self.images = Mock()
        self.paths = []

        @contextlib.contextmanager
        def local_image(_url):
            with TemporaryDirectory() as directory:
                path = Path(directory) / "input.jpg"
                self.paths.append(path)
                yield path

        self.images.download.side_effect = local_image
        self.recognizer.process_faces.return_value = (
            [[0, 0, 3, 3]],
            [("subject", 0, [1.0])],
            np.zeros((8, 8, 3), dtype=np.uint8),
        )
        self.repository.search_similar_faces.return_value = [("runner", 0.45)]
        self.repository.search_similar_photo.return_value = [("photo", 0, 0.45)]
        self.usecase = AIUseCase(
            recognizer=self.recognizer,
            repository=self.repository,
            storage=self.storage,
            bucket="photos",
            publish=self.publish,
            images=self.images,
            max_batch=10,
        )
        self.subscriber = AISubscriber(None, None, self.usecase)

    def photo_message(self):
        msg = SimpleNamespace(
            data=json.dumps(
                {
                    "photo_id": "photo",
                    "creator_id": "camera",
                    "url": "https://images.example/photo.jpg",
                    "original_filename": "race.jpg",
                }
            ).encode(),
            metadata=SimpleNamespace(
                stream="AI_STREAM",
                sequence=SimpleNamespace(stream=7),
                num_delivered=1,
            ),
            ack=AsyncMock(),
            nak=AsyncMock(),
            term=AsyncMock(),
            in_progress=AsyncMock(),
        )
        return msg

    async def test_photo_contract_and_ack_order(self):
        msg = self.photo_message()

        async def check_publish(subject, result):
            self.assertEqual(subject, "ai.single.photo")
            msg.ack.assert_not_called()
            detail = result["photo_detail"]
            self.assertEqual(
                detail,
                {
                    "id": detail["id"],
                    "photo_id": "photo",
                    "file_name": detail["file_name"],
                    "file_key": f"photo/photo/processed/{detail['file_name']}",
                    "size": detail["size"],
                    "url": f"photos/{detail['file_key']}",
                    "your_moments_type": "YOU",
                    "created_at": detail["created_at"],
                    "updated_at": detail["created_at"],
                    "type": "",
                    "checksum": "",
                    "width": 0,
                    "height": 0,
                },
            )
            self.assertEqual(
                result["user_similar_photo"],
                [
                    {
                        "id": result["user_similar_photo"][0]["id"],
                        "photo_id": "photo",
                        "user_id": "runner",
                        "similarity": 7,
                        "created_at": detail["created_at"],
                        "updated_at": detail["created_at"],
                    }
                ],
            )

        self.publish.side_effect = check_publish
        await self.subscriber.process_photo_handler(msg)
        msg.ack.assert_awaited_once()
        msg.nak.assert_not_called()
        self.assertFalse(self.paths[0].parent.exists())

    async def test_business_and_debug_logs_share_job_correlation(self):
        msg = self.photo_message()
        with self.assertLogs(level="DEBUG") as logs:
            await self.subscriber.process_photo_handler(msg)
        formatter = EventFormatter("test")
        events = [json.loads(formatter.format(record)) for record in logs.records]
        published = next(
            event for event in events if event["event"] == "matching_result_published"
        )
        self.assertEqual(published["correlation_id"], "AI_STREAM:7")
        self.assertEqual(published["category"], "business")
        self.assertEqual(published["photos_processed"], 1)
        self.assertEqual(published["photos_with_matches"], 1)
        self.assertEqual(published["match_count"], 1)
        recognize = next(event for event in events if event.get("stage") == "recognize")
        self.assertEqual(recognize["correlation_id"], "AI_STREAM:7")
        self.assertNotIn("https://images.example", json.dumps(events))
        self.assertNotIn("runner", json.dumps(events))

    async def test_valid_no_face_photo_has_empty_matches(self):
        self.recognizer.process_faces.return_value = (
            [],
            [],
            np.zeros((8, 8, 3), np.uint8),
        )
        msg = self.photo_message()
        await self.subscriber.process_photo_handler(msg)
        msg.ack.assert_awaited_once()
        self.assertEqual(self.publish.call_args.args[1]["user_similar_photo"], [])
        self.repository.store_kameramen_embedding.assert_not_called()

    async def test_upload_and_publish_failure_never_acknowledge(self):
        msg = self.photo_message()
        self.storage.fput_object.side_effect = OSError("private-url")
        with self.assertLogs(level="WARNING") as logs:
            await self.subscriber.process_photo_handler(msg)
        self.assertNotIn("private-url", "\n".join(logs.output))
        self.assertFalse(
            any(record.msg == "matching_result_published" for record in logs.records)
        )
        msg.ack.assert_not_called()
        msg.nak.assert_awaited_once_with(delay=30)
        self.publish.assert_not_called()
        self.assertFalse(self.paths[0].parent.exists())

        self.storage.fput_object.side_effect = None
        self.publish.side_effect = TimeoutError()
        replay = self.photo_message()
        await self.subscriber.process_photo_handler(replay)
        replay.ack.assert_not_called()
        replay.nak.assert_awaited_once_with(delay=30)
        self.assertNotEqual(*self.paths)
        self.assertEqual(self.repository.store_kameramen_embedding.call_count, 2)

    async def test_invalid_json_is_terminal(self):
        msg = self.photo_message()
        msg.data = b"!"
        await self.subscriber.process_photo_handler(msg)
        msg.term.assert_awaited_once()
        msg.ack.assert_not_called()

    async def test_invalid_image_is_distinct_from_no_faces(self):
        msg = self.photo_message()
        self.recognizer.process_faces.side_effect = InvalidJob("Unreadable")
        await self.subscriber.process_photo_handler(msg)
        msg.term.assert_awaited_once()
        msg.ack.assert_not_called()
        self.publish.assert_not_called()

    async def test_facecam_lookup_failure_does_not_publish(self):
        self.repository.search_similar_photo.side_effect = OSError()
        success, _ = await self.usecase.process_facecam(
            "runner", "account", "https://images.example"
        )
        self.assertFalse(success)
        self.publish.assert_not_called()

    async def test_facecam_contract_and_hit_limit(self):
        self.repository.search_similar_photo.return_value *= 7
        self.assertEqual(
            await self.usecase.process_facecam(
                "runner", "account", "https://images.example"
            ),
            (True, ""),
        )
        subject, result = self.publish.call_args.args
        self.assertEqual(subject, "ai.single.facecam")
        self.assertEqual(set(result), {"facecam", "user_similar_photo"})
        self.assertEqual(result["facecam"]["user_id"], "runner")
        self.assertTrue(result["facecam"]["is_processed"])
        self.assertEqual(len(result["user_similar_photo"]), 5)
        self.storage.fput_object.assert_not_called()

    async def test_batch_flags_and_failed_second_item(self):
        batch = AIBulkPhoto("batch", "camera")
        photos = [
            AIPhoto(id, "race.jpg", collection_url="https://images.example")
            for id in ("a", "b")
        ]
        self.assertEqual(
            await self.usecase.process_photo_bulk(batch, photos), (True, "")
        )
        subject, result = self.publish.call_args.args
        self.assertEqual(subject, "ai.bulk.photo")
        self.assertEqual(
            result["bulk_photo"],
            {"id": "batch", "creator_id": "camera", "bulk_photo_status": "SUCCESS"},
        )
        items = result["bulk_user_similar_photo"]
        self.assertEqual(
            [item["photo_detail"]["photo_id"] for item in items], ["a", "b"]
        )
        for field in ("is_wishlist", "is_resend", "is_cart", "is_favorite"):
            self.assertIs(items[0]["user_similar_photo"][0][field], False)
        self.publish.reset_mock()
        self.storage.fput_object.side_effect = [None, OSError()]
        self.assertFalse((await self.usecase.process_photo_bulk(batch, photos))[0])
        self.publish.assert_not_called()

    async def test_slow_inference_leaves_loop_responsive(self):
        released = threading.Event()
        entered = asyncio.Event()
        loop = asyncio.get_running_loop()
        result = self.recognizer.process_faces.return_value

        def recognize(*_args):
            loop.call_soon_threadsafe(entered.set)
            if not released.wait(2):
                raise TimeoutError()
            return result

        self.recognizer.process_faces.side_effect = recognize
        msg = self.photo_message()
        job = asyncio.create_task(self.subscriber.process_photo_handler(msg))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            msg.ack.assert_not_called()
        finally:
            released.set()
            await job
        msg.ack.assert_awaited_once()


class BoundaryTests(TestCase):
    def test_score_boundaries(self):
        for level, threshold in enumerate(SCORE_BOUNDS, 1):
            self.assertEqual(get_similarity_level(threshold), level)
            self.assertEqual(get_similarity_level(threshold - 0.00001), level - 1 or "")

    def test_rpc_calls_await_usecase(self):
        usecase = Mock(
            process_photo=AsyncMock(return_value=(True, "")),
            process_facecam=AsyncMock(return_value=(False, "publish failed")),
            process_photo_bulk=AsyncMock(return_value=(True, "")),
        )
        handler = AIHandler(usecase)
        photo = ai_pb2.ProcessPhotoRequest(id="photo", creator_id="creator")
        self.assertEqual(handler.ProcessPhoto(photo, None).status, 200)
        self.assertEqual(
            handler.ProcessFacecam(ai_pb2.ProcessFacecamRequest(), None).status, 500
        )
        self.assertEqual(
            handler.ProcessBulkPhoto(ai_pb2.ProcessBulkPhotoRequest(), None).status, 200
        )
        usecase.process_photo.assert_awaited_once()
        usecase.process_facecam.assert_awaited_once()
        usecase.process_photo_bulk.assert_awaited_once()
