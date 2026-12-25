import os

from minio import Minio


def create_minio_client() -> tuple[Minio, str]:
    names = ("MINIO_ENDPOINT", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "BUCKET_NAME")
    for name in names:
        if not os.getenv(name):
            raise ValueError(f"Missing setting: {name}")

    bucket = os.environ["BUCKET_NAME"]
    secure = os.getenv("MINIO_SECURE", "false").lower()
    if secure not in {"true", "false"}:
        raise ValueError("MINIO_SECURE must be true or false")
    client = Minio(
        os.environ["MINIO_ENDPOINT"],
        access_key=os.environ["MINIO_ACCESS_KEY"],
        secret_key=os.environ["MINIO_SECRET_KEY"],
        secure=secure == "true",
        region=os.getenv("REGION") or None,
    )
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
    return client, bucket
