import asyncio
import logging
from threading import Lock
from uuid import uuid4

from internal.config.logging_config import correlation_id, log_event

from internal.model.ai_model import AIBulkPhoto, AIPhoto
from internal.pb import ai_pb2, ai_pb2_grpc
from internal.services.image_files import InvalidJob


logger = logging.getLogger(__name__)


class AIHandler(ai_pb2_grpc.AiServiceServicer):
    def __init__(self, ai_usecase):
        self.ai_usecase = ai_usecase
        self.processing = Lock()

    def _response(self, response_type, operation):
        token = correlation_id.set(str(uuid4()))
        try:
            try:
                with self.processing:
                    success, error = asyncio.run(operation)
                status = 200 if success else 500
            except InvalidJob:
                status, error = 400, "Invalid input"
            log_event(
                logger,
                logging.DEBUG if status == 200 else logging.WARNING,
                "grpc_request_completed",
                status=status,
                operation=response_type.DESCRIPTOR.name,
            )
            return response_type(status=status, error=error)
        finally:
            correlation_id.reset(token)

    def ProcessPhoto(self, request, context):
        return self._response(
            ai_pb2.ProcessPhotoResponse,
            self.ai_usecase.process_photo(
                request.id, request.creator_id, request.url, request.original_filename
            ),
        )

    def ProcessFacecam(self, request, context):
        return self._response(
            ai_pb2.ProcessFacecamResponse,
            self.ai_usecase.process_facecam(
                request.id, request.creator_id, request.url
            ),
        )

    def ProcessBulkPhoto(self, request, context):
        return self._response(
            ai_pb2.ProcessBulkPhotoResponse,
            self.ai_usecase.process_photo_bulk(
                AIBulkPhoto(
                    id=request.process_bulk_ai.id,
                    creator_id=request.process_bulk_ai.creator_id,
                ),
                [
                    AIPhoto(
                        id=photo.id,
                        original_filename=photo.original_filename,
                        compressed_url=photo.compressed_url,
                        collection_url=photo.collection_url,
                    )
                    for photo in request.process_ai
                ],
            ),
        )
