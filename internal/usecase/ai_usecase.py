import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from ulid import ULID

from internal.config.logging_config import log_event, track_stage
from internal.model.ai_model import AIBulkPhoto, AIPhoto
from internal.publisher.jetstream import (
    BULK_PHOTO_TOPIC,
    SINGLE_FACECAM_TOPIC,
    SINGLE_PHOTO_TOPIC,
)
from internal.services.image_files import (
    ImageFiles,
    InvalidJob,
    validate_filename,
    validate_id,
)
from internal.usecase.results import (
    build_bulk_result,
    build_match,
    build_photo_result,
    get_similarity_level,
)

if TYPE_CHECKING:
    from minio import Minio

    from internal.repository.ai_repository import VectorRepository
    from internal.services.face_recognizer_service import FaceRecognizer

logger = logging.getLogger(__name__)


class AIUseCase:
    def __init__(
        self,
        *,
        recognizer: "FaceRecognizer",
        repository: "VectorRepository",
        storage: "Minio",
        bucket: str,
        publish: Callable[[str, dict], Awaitable[None]],
        images: ImageFiles,
        max_batch: int,
    ):
        self.recognizer = recognizer
        self.repository = repository
        self.storage = storage
        self.bucket = bucket
        self.publish = publish
        self.images = images
        self.max_batch = max_batch

    async def process_photo(
        self, photo_id: str, creator_id: str, file_url: str, original_filename: str
    ) -> tuple[bool, str]:
        return await self._run(
            SINGLE_PHOTO_TOPIC,
            self._photo,
            photo_id,
            creator_id,
            file_url,
            original_filename,
        )

    async def process_facecam(
        self, user_id: str, creator_id: str, file_url: str
    ) -> tuple[bool, str]:
        return await self._run(
            SINGLE_FACECAM_TOPIC, self._facecam, user_id, creator_id, file_url
        )

    async def process_photo_bulk(
        self, batch: AIBulkPhoto, photos: Sequence[AIPhoto]
    ) -> tuple[bool, str]:
        return await self._run(BULK_PHOTO_TOPIC, self._batch, batch, photos)

    async def _run(
        self, subject: str, process: Callable[..., dict], *args
    ) -> tuple[bool, str]:
        started = monotonic()
        stage = "process"
        try:
            result = await asyncio.to_thread(process, *args)
            stage = "publish"
            with track_stage(logger, "publish"):
                await self.publish(subject, result)
        except InvalidJob:
            raise
        except Exception as error:
            log_event(
                logger,
                logging.WARNING,
                "job_failed",
                result_subject=subject,
                stage=stage,
                error_type=type(error).__name__,
                duration_ms=round((monotonic() - started) * 1000),
            )
            return False, f"{stage} failed"
        if subject == SINGLE_FACECAM_TOPIC:
            photos_processed = 0
            facecams_processed = 1
            match_count = len(result["user_similar_photo"])
            photos_with_matches = 0
        else:
            photos = (
                result["bulk_user_similar_photo"]
                if subject == BULK_PHOTO_TOPIC
                else [result]
            )
            counts = [len(photo["user_similar_photo"]) for photo in photos]
            photos_processed = len(photos)
            facecams_processed = 0
            match_count = sum(counts)
            photos_with_matches = sum(count > 0 for count in counts)

        log_event(
            logger,
            logging.INFO,
            "matching_result_published",
            category="business",
            result_subject=subject,
            photos_processed=photos_processed,
            facecams_processed=facecams_processed,
            match_count=match_count,
            photos_with_matches=photos_with_matches,
            duration_ms=round((monotonic() - started) * 1000),
        )
        return True, ""

    def _validate_photo(
        self, photo_id: str, creator_id: str, url: str, filename: str
    ) -> None:
        validate_id(photo_id)
        validate_id(creator_id)
        validate_filename(filename)
        self.images.validate_url(url)

    def _batch(self, batch: AIBulkPhoto, photos: Sequence[AIPhoto]) -> dict:
        validate_id(batch.id)
        validate_id(batch.creator_id)
        if len(photos) > self.max_batch:
            raise InvalidJob("Batch exceeds item limit")
        for photo in photos:
            self._validate_photo(
                photo.id,
                batch.creator_id,
                photo.compressed_url or photo.collection_url or "",
                photo.original_filename,
            )
        results = [
            self._photo(
                photo.id,
                batch.creator_id,
                photo.compressed_url or photo.collection_url or "",
                photo.original_filename,
            )
            for photo in photos
        ]
        return build_bulk_result(batch.id, batch.creator_id, results)

    def _photo(self, photo_id: str, creator_id: str, url: str, filename: str) -> dict:
        import cv2

        self._validate_photo(photo_id, creator_id, url, filename)
        now = datetime.now(timezone.utc).isoformat()
        matches = []
        with self.images.download(url) as path:
            with track_stage(logger, "recognize"):
                boxes, faces, image = self.recognizer.process_faces(str(path), photo_id)
            with track_stage(logger, "match"):
                for _, face_id, embedding in faces:
                    self.repository.store_kameramen_embedding(
                        photo_id, creator_id, face_id, embedding
                    )
                    for user_id, score in self.repository.search_similar_faces(
                        embedding, creator_id
                    ):
                        if user_id and (level := get_similarity_level(score)):
                            matches.append(self._match(photo_id, user_id, level, now))

            for x1, y1, x2, y2 in boxes:
                cv2.rectangle(
                    image, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2
                )
            processed = path.with_name("processed.jpg")
            if not cv2.imwrite(str(processed), image):
                raise OSError("Could not write processed image")
            original = Path(filename)
            name = f"{original.stem}_{ULID()}{original.suffix}"
            key = f"photo/{photo_id}/processed/{name}"
            size = processed.stat().st_size
            with track_stage(logger, "upload"):
                self.storage.fput_object(self.bucket, key, str(processed))
        return build_photo_result(
            {
                "id": str(ULID()),
                "photo_id": photo_id,
                "file_name": name,
                "file_key": key,
                "size": size,
                "url": f"{self.bucket}/{key}",
                "your_moments_type": "YOU",
                "created_at": now,
                "updated_at": now,
            },
            matches,
        )

    def _facecam(self, user_id: str, creator_id: str, url: str) -> dict:
        validate_id(user_id)
        validate_id(creator_id)
        now = datetime.now(timezone.utc).isoformat()
        matches = []
        with self.images.download(url) as path:
            with track_stage(logger, "recognize"):
                _, faces, _ = self.recognizer.process_faces(str(path), user_id)
            with track_stage(logger, "match"):
                for _, _, embedding in faces:
                    self.repository.store_profile_embedding(
                        user_id, creator_id, embedding
                    )
                    for photo_id, _, score in self.repository.search_similar_photo(
                        embedding, creator_id
                    )[:5]:
                        if level := get_similarity_level(score):
                            matches.append(self._match(photo_id, user_id, level, now))
        return {
            "facecam": {
                "id": str(ULID()),
                "user_id": user_id,
                "is_processed": True,
                "updated_at": now,
            },
            "user_similar_photo": [build_match(match) for match in matches],
        }

    @staticmethod
    def _match(photo_id: str, user_id: str, level: int, now: str) -> dict:
        return {
            "id": str(ULID()),
            "photo_id": photo_id,
            "user_id": user_id,
            "similarity": level,
            "created_at": now,
            "updated_at": now,
        }
