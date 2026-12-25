import logging
import os
from pathlib import Path

import consul
import grpc
from dotenv import load_dotenv

from internal.pb import photo_pb2_grpc

logger = logging.getLogger(__name__)
_grpc_stub = None


def load_environment() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def create_usecase(publish):
    from internal.config.minio_config import create_minio_client
    from internal.repository.ai_repository import VectorRepository
    from internal.services.face_recognizer_service import FaceRecognizer
    from internal.services.image_files import ImageFiles
    from internal.usecase.ai_usecase import AIUseCase

    limits = {}
    for name, default in (
        ("AI_IMAGE_MAX_BYTES", 32 * 1024 * 1024),
        ("AI_IMAGE_MAX_PIXELS", 50_000_000),
        ("AI_BATCH_MAX_ITEMS", 100),
    ):
        try:
            value = int(os.getenv(name, default))
            if value <= 0:
                raise ValueError
        except ValueError:
            raise ValueError(f"{name} must be a positive integer") from None
        limits[name] = value

    hosts = frozenset(
        host.strip().lower()
        for host in os.getenv("AI_IMAGE_HOSTS", "").split(",")
        if host.strip()
    )
    storage, bucket = create_minio_client()
    return AIUseCase(
        storage=storage,
        bucket=bucket,
        recognizer=FaceRecognizer(),
        repository=VectorRepository(),
        publish=publish,
        images=ImageFiles(
            hosts, limits["AI_IMAGE_MAX_BYTES"], limits["AI_IMAGE_MAX_PIXELS"]
        ),
        max_batch=limits["AI_BATCH_MAX_ITEMS"],
    )


def get_photo_service_stub():
    global _grpc_stub
    if _grpc_stub is not None:
        return _grpc_stub

    try:
        consul_host = os.getenv("CONSUL_HOST", "localhost")
        consul_port = int(os.getenv("CONSUL_PORT", 8500))
        photo_svc_name = os.getenv("PHOTO_SVC_NAME", "photo-svc-grpc")

        print(f"🔍 Query ke Consul: {photo_svc_name} di {consul_host}:{consul_port}")
        c = consul.Consul(host=consul_host, port=consul_port)

        services = c.agent.services()
        photo_service = next(
            (svc for svc in services.values() if svc["Service"] == photo_svc_name), None
        )

        if not photo_service:
            raise RuntimeError(
                f"❌ Service '{photo_svc_name}' tidak ditemukan di Consul."
            )

        address = photo_service.get("Address")
        if not address:
            tagged = photo_service.get("TaggedAddresses", {})
            address = tagged.get("lan_ipv4", {}).get("Address", "localhost")

        port = photo_service["Port"]
        target = f"{address}:{port}"
        print(f"🔌 Membuat gRPC channel ke {target}")

        channel = grpc.insecure_channel(target)
        grpc.channel_ready_future(channel).result(timeout=3)
        print("✅ gRPC channel siap")

        _grpc_stub = photo_pb2_grpc.PhotoServiceStub(channel)
        return _grpc_stub

    except Exception as e:
        logger.error("Photo service discovery failed: %s", type(e).__name__)
        raise
