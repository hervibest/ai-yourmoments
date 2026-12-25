import logging
import os
import socket
import grpc
import consul
import threading
import time
import signal
import sys
from concurrent import futures
import nats

from internal.config.logging_config import configure_logging, log_event
from internal.pb import ai_pb2_grpc, ai_pb2
from internal.delivery.grpc.ai_handler import AIHandler
from internal.dependency import create_usecase, load_environment
from internal.publisher.jetstream import publish_json
from grpc_reflection.v1alpha import reflection
from grpc_health.v1 import health, health_pb2_grpc, health_pb2


logger = logging.getLogger(__name__)


async def publish_with_connection(subject: str, payload: dict) -> None:
    client = await nats.connect(os.getenv("NATS_URL", "nats://localhost:4222"))
    try:
        await publish_json(client.jetstream(), subject, payload)
    finally:
        await client.close()


def get_local_ip():
    """Kembalikan IP lokal non-loopback."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip_address = s.getsockname()[0]
    except Exception:
        ip_address = "127.0.0.1"
    finally:
        s.close()
    return ip_address


def register_with_consul(service_name, service_id, address, port, tags=None):
    """Daftarkan service ke Consul dengan TTL check."""
    c = consul.Consul(
        host=os.getenv("CONSUL_HOST", "localhost"),
        port=int(os.getenv("CONSUL_PORT", "8500")),
    )

    try:
        c.agent.service.deregister(service_id)
        log_event(logger, logging.DEBUG, "consul_stale_registration_removed")
    except Exception as e:
        log_event(
            logger,
            logging.WARNING,
            "consul_deregister_failed",
            error_type=type(e).__name__,
        )

    check = {
        "TTL": os.getenv("CONSUL_TTL", "10s"),
        "DeregisterCriticalServiceAfter": os.getenv("CONSUL_DEREGISTER_AFTER", "1m"),
    }

    c.agent.service.register(
        name=service_name,
        service_id=service_id,
        address=address,
        port=port,
        tags=tags or [],
        check=check,
    )
    log_event(logger, logging.INFO, "consul_registered")
    return c


def ttl_heartbeat(consul_client, service_id, interval=5):
    """Kirim heartbeat TTL secara periodik ke Consul."""
    check_id = f"service:{service_id}"
    while True:
        try:
            consul_client.agent.check.ttl_pass(check_id)
            log_event(logger, logging.DEBUG, "consul_heartbeat_sent")
        except Exception as e:
            log_event(
                logger,
                logging.WARNING,
                "consul_heartbeat_failed",
                error_type=type(e).__name__,
            )
        time.sleep(interval)


def serve():
    load_environment()
    configure_logging("yourmoments-grpc")
    GRPC_HOST = os.getenv("GRPC_HOST", "0.0.0.0")
    GRPC_PORT = int(os.getenv("GRPC_PORT", "50051"))
    SERVICE_NAME = os.getenv("SERVICE_NAME", "ai-svc-grpc")
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=5))

    # Dependency injection
    usecase = create_usecase(publish_with_connection)
    handler = AIHandler(usecase)
    ai_pb2_grpc.add_AiServiceServicer_to_server(handler, server)

    # gRPC Health check internal
    health_servicer = health.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)

    # Enable reflection
    SERVICE_NAMES = (
        ai_pb2.DESCRIPTOR.services_by_name["AiService"].full_name,
        health_pb2.DESCRIPTOR.services_by_name["Health"].full_name,
        reflection.SERVICE_NAME,
    )
    reflection.enable_server_reflection(SERVICE_NAMES, server)

    # Set Health status
    health_servicer.set(SERVICE_NAME, health_pb2.HealthCheckResponse.SERVING)

    server.add_insecure_port(f"{GRPC_HOST}:{GRPC_PORT}")
    server.start()
    log_event(logger, logging.INFO, "grpc_started", port=GRPC_PORT)

    # Register to Consul
    ip_address = get_local_ip()
    service_id = f"{SERVICE_NAME}-{GRPC_PORT}"
    consul_client = register_with_consul(
        SERVICE_NAME, service_id, ip_address, GRPC_PORT, tags=["grpc", "ai"]
    )

    # Heartbeat thread
    heartbeat_thread = threading.Thread(
        target=ttl_heartbeat, args=(consul_client, service_id), daemon=True
    )
    heartbeat_thread.start()

    # Graceful shutdown handler
    def shutdown_handler(signum, frame):
        log_event(logger, logging.INFO, "grpc_stopping", signal=signum)
        try:
            consul_client.agent.service.deregister(service_id)
            log_event(logger, logging.DEBUG, "consul_deregistered")
        except Exception as e:
            log_event(
                logger,
                logging.WARNING,
                "consul_deregister_failed",
                error_type=type(e).__name__,
            )

        server.stop(grace=30).wait()
        log_event(logger, logging.INFO, "grpc_stopped")
        sys.exit(0)

    # Register signal handlers
    signal.signal(signal.SIGINT, shutdown_handler)
    signal.signal(signal.SIGTERM, shutdown_handler)

    server.wait_for_termination()


if __name__ == "__main__":
    serve()
