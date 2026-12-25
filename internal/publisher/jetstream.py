import json

SINGLE_PHOTO_TOPIC = "ai.single.photo"
SINGLE_FACECAM_TOPIC = "ai.single.facecam"
BULK_PHOTO_TOPIC = "ai.bulk.photo"


async def publish_json(js, subject: str, payload: dict) -> None:
    await js.publish(subject, json.dumps(payload).encode("utf-8"))
