import logging
import os
import time

from pymilvus import Collection, CollectionSchema, DataType, FieldSchema, connections

from internal.config.logging_config import log_event

logger = logging.getLogger(__name__)


def create_collection(name, fields):
    schema = CollectionSchema(fields, description=f"{name} collection")
    return Collection(name, schema)


class VectorRepository:
    def __init__(self):
        host = os.getenv("MILVUS_HOST", "localhost")
        port = os.getenv("MILVUS_PORT", "19530")

        for attempt in range(10):
            try:
                connections.connect("default", host=host, port=port)
                break
            except Exception as e:
                log_event(
                    logger,
                    logging.WARNING,
                    "milvus_connect_failed",
                    error_type=type(e).__name__,
                    attempt=attempt + 1,
                )
                if attempt < 9:
                    time.sleep(5)
        else:
            raise RuntimeError("Could not connect to Milvus after 10 attempts")

        self.kameramen_collection = create_collection(
            "kameramen_faces",
            [
                FieldSchema(
                    name="photo_id",
                    dtype=DataType.VARCHAR,
                    max_length=50,
                    is_primary=True,
                ),
                FieldSchema(
                    name="creator_id",
                    dtype=DataType.VARCHAR,
                    max_length=50,
                ),
                FieldSchema(name="face_id", dtype=DataType.INT64),
                FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=512),
            ],
        )

        self.face_recognition_collection = create_collection(
            "face_recognition",
            [
                FieldSchema(
                    name="user_id",
                    dtype=DataType.VARCHAR,
                    max_length=50,
                    is_primary=True,
                ),
                FieldSchema(
                    name="creator_id",
                    dtype=DataType.VARCHAR,
                    max_length=50,
                ),
                FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=512),
            ],
        )

        index_params = {
            "index_type": "IVF_FLAT",
            "metric_type": "COSINE",
            "params": {"nlist": 128},
        }

        self.kameramen_collection.create_index("embedding", index_params)
        self.face_recognition_collection.create_index("embedding", index_params)

    def store_profile_embedding(self, user_id, creator_id, embedding):
        self.face_recognition_collection.load()

        self.face_recognition_collection.insert([[user_id], [creator_id], [embedding]])

    def store_kameramen_embedding(self, photo_id, creator_id, face_id, embedding):
        self.kameramen_collection.load()

        self.kameramen_collection.insert(
            [[photo_id], [creator_id], [face_id], [embedding]]
        )

    def search_similar_faces(
        self, embedding, creator_id_to_exclude, top_k=5, similarity_threshold=0.3
    ):
        self.face_recognition_collection.load()

        search_params = {"metric_type": "COSINE", "params": {"nprobe": 10}}

        expr = f'creator_id != "{creator_id_to_exclude}"'

        search_result = self.face_recognition_collection.search(
            [embedding],
            "embedding",
            search_params,
            top_k,
            expr=expr,
            output_fields=["user_id", "creator_id"],
        )

        return [
            (match.entity.get("user_id"), match.distance)
            for match in (search_result[0] if search_result else ())
            if match.distance >= similarity_threshold
        ]

    def search_similar_photo(self, embedding, creator_id_to_exclude, top_k=50):
        self.kameramen_collection.load()
        results = self.kameramen_collection.search(
            [embedding],
            "embedding",
            {"metric_type": "COSINE", "params": {"nprobe": 10}},
            top_k,
            expr=f'creator_id != "{creator_id_to_exclude}"',
            output_fields=["photo_id", "face_id", "creator_id"],
        )
        return [
            (match.entity.get("photo_id"), match.entity.get("face_id"), match.distance)
            for match in results[0]
            if match.distance >= 0.3
        ]
