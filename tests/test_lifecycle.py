import json
import os
import subprocess
import sys
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock

from app_main.worker.main import AISubscriber
from internal.publisher.jetstream import publish_json


class LifecycleTests(IsolatedAsyncioTestCase):
    async def test_drain_waits_for_job_subscriptions_before_closing_connection(self):
        client = AsyncMock(is_closed=False)
        subscriber = AISubscriber(client, None, None)
        subscription = AsyncMock()

        async def drain_job():
            client.drain.assert_not_called()
            client.close.assert_not_called()

        async def drain_connection():
            subscription.drain.assert_awaited_once()
            client.is_closed = True

        subscription.drain.side_effect = drain_job
        client.drain.side_effect = drain_connection
        subscriber.subscriptions.append(subscription)
        await subscriber.drain()
        client.drain.assert_awaited_once()
        client.close.assert_not_called()

    async def test_publications_reuse_supplied_context(self):
        js = AsyncMock()
        await publish_json(js, "ai.single.photo", {"first": True})
        await publish_json(js, "ai.single.facecam", {"second": True})
        self.assertEqual(
            [
                (call.args[0], json.loads(call.args[1]))
                for call in js.publish.await_args_list
            ],
            [
                ("ai.single.photo", {"first": True}),
                ("ai.single.facecam", {"second": True}),
            ],
        )


class StartupTests(TestCase):
    def test_import_does_not_construct_storage_or_load_model(self):
        env = {**os.environ, "MINIO_ENDPOINT": "deliberately invalid"}
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; from unittest.mock import patch; "
                    "patcher = patch('minio.Minio'); client = patcher.start(); "
                    "import app_main.worker.main, app_main.web.main; "
                    "client.assert_not_called(); assert 'insightface' not in sys.modules"
                ),
            ],
            env=env,
            check=True,
            timeout=15,
        )
