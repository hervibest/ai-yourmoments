import asyncio
import json
import logging
import os
import signal
from functools import partial

import nats
from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy, StorageType
from nats.js.errors import NotFoundError

from internal.config.logging_config import configure_logging, correlation_id, log_event
from internal.dependency import create_usecase, load_environment
from internal.model.ai_model import AIBulkPhoto, AIPhoto
from internal.publisher.jetstream import publish_json
from internal.services.image_files import InvalidJob

logger = logging.getLogger(__name__)
STREAM = "AI_STREAM"
SUBJECTS = ("AI.PHOTO.PROCESS", "AI.FACECAM.PROCESS", "AI.BULK_PHOTO.PROCESS")


class AISubscriber:
    def __init__(self, nc, js, ai_usecase):
        self.nc = nc
        self.subscriptions = []
        self.js = js
        self.ai_usecase = ai_usecase
        self.max_retries = 3
        self.retry_delay = 5
        self.processing = asyncio.Lock()

    async def _ensure_stream_exists(self) -> bool:
        for attempt in range(self.max_retries):
            try:
                try:
                    stream = await self.js.stream_info(STREAM)
                except NotFoundError:
                    await self.js.add_stream(
                        name=STREAM,
                        subjects=list(SUBJECTS),
                        max_msgs=10000,
                        max_age=2600 * 1_000_000,
                        storage=StorageType.FILE,
                    )
                    return True
                if set(stream.config.subjects or ()) != set(SUBJECTS):
                    log_event(
                        logger, logging.ERROR, "stream_subject_mismatch", stream=STREAM
                    )
                    return False
                return True
            except Exception as error:
                log_event(
                    logger,
                    logging.WARNING,
                    "stream_check_failed",
                    stream=STREAM,
                    error_type=type(error).__name__,
                )
                if attempt + 1 < self.max_retries:
                    await asyncio.sleep(self.retry_delay)
        return False

    async def process_photo_handler(self, msg):
        await self._handle(
            msg,
            lambda data: self.ai_usecase.process_photo(
                data["photo_id"],
                data["creator_id"],
                data["url"],
                data["original_filename"],
            ),
            30,
        )

    async def process_facecam_handler(self, msg):
        await self._handle(
            msg,
            lambda data: self.ai_usecase.process_facecam(
                data["user_id"], data["creator_id"], data["url"]
            ),
            30,
        )

    async def process_bulk_photo_handler(self, msg):
        def process(data):
            batch = AIBulkPhoto(id=data["bulk_photo_id"], creator_id=data["creator_id"])
            photos = data["photos"]
            if not isinstance(photos, list) or len(photos) > self.ai_usecase.max_batch:
                raise InvalidJob("Invalid batch")
            return self.ai_usecase.process_photo_bulk(
                batch,
                [
                    AIPhoto(
                        id=photo["id"],
                        collection_url=photo["collection_url"],
                        original_filename=photo["original_filename"],
                    )
                    for photo in photos
                ],
            )

        await self._handle(msg, process, 60)

    async def _handle(self, msg, process, retry_delay: int) -> None:
        metadata = msg.metadata
        token = correlation_id.set(f"{metadata.stream}:{metadata.sequence.stream}")
        try:
            await self._deliver(msg, process, retry_delay, metadata.num_delivered)
        finally:
            correlation_id.reset(token)

    async def _deliver(self, msg, process, retry_delay: int, delivery: int) -> None:
        log_event(logger, logging.DEBUG, "job_received", delivery=delivery)
        try:
            data = json.loads(msg.data)
        except (ValueError, UnicodeError):
            await msg.term()
            log_event(
                logger,
                logging.WARNING,
                "job_rejected",
                reason="invalid_json",
                delivery=delivery,
            )
            return

        heartbeat = asyncio.create_task(self._keep_alive(msg))
        try:
            async with self.processing:
                success, _ = await process(data)
        except InvalidJob:
            await msg.term()
            log_event(
                logger,
                logging.WARNING,
                "job_rejected",
                reason="invalid_input",
                delivery=delivery,
            )
        except Exception as error:
            await msg.nak(delay=retry_delay * 2)
            log_event(
                logger,
                logging.WARNING,
                "job_retry_requested",
                error_type=type(error).__name__,
                delivery=delivery,
                retry_delay_seconds=retry_delay * 2,
            )
        else:
            if success:
                await msg.ack()
                log_event(logger, logging.DEBUG, "job_acknowledged", delivery=delivery)
            else:
                await msg.nak(delay=retry_delay)
                log_event(
                    logger,
                    logging.WARNING,
                    "job_retry_requested",
                    reason="processing_or_publication_failed",
                    delivery=delivery,
                    retry_delay_seconds=retry_delay,
                )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _keep_alive(self, msg) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                await msg.in_progress()
            except Exception as error:
                log_event(
                    logger,
                    logging.WARNING,
                    "job_heartbeat_failed",
                    error_type=type(error).__name__,
                )

    async def start_subscribers(self) -> None:
        if not await self._ensure_stream_exists():
            raise RuntimeError("Could not initialize AI_STREAM")

        handlers = (
            ("AI_PHOTO_CONSUMER_V1", self.process_photo_handler),
            ("AI_FACECAM_CONSUMER_V1", self.process_facecam_handler),
            ("AI_BULK_PHOTO_CONSUMER_V1", self.process_bulk_photo_handler),
        )
        for subject, (consumer, handler) in zip(SUBJECTS, handlers):
            for attempt in range(self.max_retries):
                try:
                    subscription = await self.js.subscribe(
                        subject,
                        cb=handler,
                        manual_ack=True,
                        durable=f"{consumer}_DURABLE_V4",
                        config=ConsumerConfig(
                            deliver_policy=DeliverPolicy.NEW,
                            ack_policy=AckPolicy.EXPLICIT,
                            max_deliver=5,
                            max_ack_pending=1,
                        ),
                    )
                    self.subscriptions.append(subscription)
                    log_event(
                        logger, logging.INFO, "consumer_subscribed", subject=subject
                    )
                    break
                except Exception as error:
                    log_event(
                        logger,
                        logging.WARNING,
                        "consumer_subscription_failed",
                        subject=subject,
                        error_type=type(error).__name__,
                        attempt=attempt + 1,
                    )
                    if attempt + 1 == self.max_retries:
                        raise
                    await asyncio.sleep(self.retry_delay)

    async def drain(self) -> None:
        # Leave the NATS request inbox active while callbacks publish their results.
        try:
            async with asyncio.timeout(300):
                await asyncio.gather(*(sub.drain() for sub in self.subscriptions))
            await self.nc.drain()
        finally:
            if not self.nc.is_closed:
                await self.nc.close()


async def main() -> None:
    load_environment()
    configure_logging("yourmoments-worker")
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, shutdown.set)

    async def notify_shutdown() -> None:
        shutdown.set()

    async with asyncio.timeout(25):
        nc = await nats.connect(
            os.getenv("NATS_URL", "nats://localhost:4222"),
            max_reconnect_attempts=-1,
            reconnect_time_wait=2,
            closed_cb=notify_shutdown,
        )
    log_event(logger, logging.INFO, "broker_connected")
    subscriber = None
    try:
        js = nc.jetstream()
        usecase = await asyncio.to_thread(create_usecase, partial(publish_json, js))
        subscriber = AISubscriber(nc, js, usecase)
        if not shutdown.is_set():
            await subscriber.start_subscribers()
        await shutdown.wait()
        log_event(logger, logging.INFO, "worker_stopping")
    finally:
        if not nc.is_closed:
            if subscriber is not None and nc.is_connected:
                await subscriber.drain()
            else:
                await nc.close()


if __name__ == "__main__":
    asyncio.run(main())
