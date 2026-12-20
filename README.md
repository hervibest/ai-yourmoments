# YourMoments face matching

YourMoments helps people find photos they may appear in. A photographer can upload a group photo before or after someone submits a **facecam** (a reference image linked to a user). The service compares faces in either order and publishes candidate links between users and photos.

For a nontechnical walkthrough, start with the [business guide](docs/business.md).

**Integration path:** send JSON jobs through NATS JetStream and consume the corresponding result events. The [Docker image](Dockerfile) starts the worker. The separate gRPC server has a [processing defect](docs/issues.md#grpc-processing).

**Operational warning:** the worker can acknowledge a job even when no result was published. It can also delete an existing input stream if its subjects differ. Read the [startup checks](docs/operations.md#before-starting) before connecting to shared infrastructure.

## Where to start

| Goal | Guide |
| --- | --- |
| Understand the product and its limits | [Business guide](docs/business.md) or [short summary](#business-workflow) |
| Follow a job through the code and storage | [Architecture](#architecture) |
| Integrate a producer or consumer | [Message examples, fields and scoring](docs/contracts.md) |
| Start the worker, verify results or diagnose failures | [Operations guide](docs/operations.md) |
| Decide what to fix and how to test it | [Known issues and verification criteria](docs/issues.md) |

## Business workflow

Imagine a runner looking for pictures from a race. The runner submits a facecam and a photographer uploads a finish-line photo.

| What arrives | What the service does | What the caller can expect on success |
| --- | --- | --- |
| Facecam | Associates each detected face with the supplied user and searches stored photo faces | A processing flag and zero or more candidate photos |
| Single photo | Stores each detected face and searches stored user faces | A copy with green face boxes, its file metadata and zero or more candidate users |
| Photo batch | Processes photos sequentially under one creator ID | One aggregate event containing photo details and matches for included items |

If the photo arrives first, the runner's later facecam can find it. If the facecam arrives first, the later photo can find the runner. **Listen to both result paths.** An earlier event is never edited to add later matches.

Three rules affect what the runner sees.

- Both searches exclude records with the incoming `creator_id`. If both uploads use the same creator ID, the pair is excluded even for identical images. There is no event or album filter in the query.
- A valid image with no faces can still produce a processed photo or an `is_processed: true` facecam with an empty match list. A group facecam can associate several faces with one user. Use a single-person reference image.
- A match means the model found a similar face. The score level does not establish identity or permission to view a photo. A downstream application must decide which photos a user can access.

This repository ends at result publication. It contains no gallery, purchase flow, notification service or downstream consumer that persists those links. The matching rules describe current code. Product decisions that still need confirmation are listed in [open questions](docs/issues.md#product-questions).

## Architecture

```mermaid
flowchart LR
    Producer[Upstream application] -->|JSON job| Input[(AI_STREAM)]
    Input --> Worker[Python worker]
    Worker -->|GET image| Source[Image host]
    Worker -->|Local file| Model[OpenCV and InsightFace]
    Model -->|Boxes and face vectors| Worker
    Worker <-->|Insert and search| DB[(Milvus)]
    Worker -->|Annotated photos only| Store[(MinIO)]
    Worker -->|JSON result| Output[(JetStream result subjects)]
    Output --> Consumer[Downstream application]
```

1. The [worker](app_main/worker/main.py) subscribes to three subjects, decodes JSON and passes fields to [AIUseCase](internal/usecase/ai_usecase.py). Batch items use [dataclasses](internal/model/ai_model.py).
2. The use case downloads each image to `/tmp/{photo_id}.jpg` or `/tmp/{user_id}.jpg`. The [recognizer](internal/services/face_recognizer_service.py) reads it with OpenCV, converts BGR to RGB and runs InsightFace `buffalo_l`. Each face produces a bounding box and a 512-number vector (an embedding used for comparison).
3. The [vector repository](internal/repository/ai_repository.py) stores each vector and searches the opposite collection. [Dependency factories](internal/dependency.py) reuse the recognizer and repository within a process after first use.
4. For photos, the use case draws boxes, writes a JPEG and uploads it using the [MinIO client](internal/config/minio_config.py). Facecams skip the upload. The normal completion path removes local images.
5. The [publisher](internal/publisher/jetstream.py) opens a NATS connection, publishes one JSON result and drains the connection. The worker then decides whether to acknowledge the input. Database writes, uploads, publication and acknowledgment are separate operations. A failure can leave partial results.

### Stored data

| Location | Data written | Important detail |
| --- | --- | --- |
| Milvus `kameramen_faces` | `photo_id` (primary key), `creator_id`, `face_id`, `embedding` | `face_id` is a zero-based index within a photo. It is absent from the primary key. |
| Milvus `face_recognition` | `user_id` (primary key), `creator_id`, `embedding` | Multiple detections or resubmissions reuse the same key. |
| MinIO | `photo/{photo_id}/processed/{original_stem}_{ULID}{original_extension}` | The bytes are JPEG even when the original extension differs. |
| JetStream | Jobs and result events | Results carry IDs and score levels. They omit raw vectors and box coordinates. |

Milvus string fields have a maximum length of 50. Both vector fields use `FLOAT_VECTOR` with dimension 512, an `IVF_FLAT` index, cosine similarity, `nlist=128` and search `nprobe=10`. The [matching rules](docs/contracts.md#matching-rules) explain the limits per face.

### Other code paths

The [web entry point](app_main/web/main.py) runs gRPC with reflection, health reporting and Consul registration. It is a separate process. The [photo service adapter](internal/adapter/photo_service.py) and [Celery configuration](internal/config/celery_config.py) remain in the tree. The worker calls the use cases directly and publishes results through JetStream. It does not require a Celery worker or a photo-service gRPC callback.
