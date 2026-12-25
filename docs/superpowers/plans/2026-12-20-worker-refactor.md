# YourMoments worker refactor implementation plan

> **For agentic workers:** Use the executing-plans or subagent-driven-development skill to implement this plan task by task. Check off each verified step.

**Goal** — Make it possible to follow one photo from receipt to a published result, tell exactly where it failed, and change it without breaking facecam or batch consumers.

**Architecture** — Keep the current Python worker, recognition service, vector repository and JetStream publisher. The worker owns delivery decisions. The use case coordinates processing and publication. Image handling owns temporary files. Pure functions build the outgoing JSON.

**Tech stack** — Python 3.11, standard-library unittest and mock, NATS JetStream, Milvus, MinIO, OpenCV and InsightFace.

**Spec** — Preserve the [business rules](../../business.md) and [message contracts](../../contracts.md). Address the [documented failure paths](../../issues.md) in separate changes from mechanical refactoring.

**Status** — Core refactor implemented in the working tree. The phase table records implementation and verification. The remaining checklist tracks rollout work.

## Verification record

- Offline coverage exercises stream preservation, the three result shapes, invalid inputs, publish failure, event-loop responsiveness, client drain ordering and gRPC handler execution.
- The implementation keeps the existing InsightFace model, result subjects, scoring and Milvus schema. Validation adds configurable image and batch limits. Invalid jobs can terminate instead of retrying.
- All 22 offline checks passed locally and inside the network-disabled Docker image. Ruff and mypy passed. The image excluded both local environment files and loaded the bundled CPU model. A disposable JetStream instance verified stream preservation and acknowledged an in-flight job after publishing during shutdown.
- Shared deployment remains pending. An interrupted publish or partial batch can repeat storage writes. Interrupted publication and redelivery, downstream deduplication and representative performance need isolated integration checks before rollout.

## Phase status

| Phase | Status | Evidence or remaining work |
| --- | --- | --- |
| 1. Stream safety | Verified | A disposable JetStream instance preserved a queued message when startup found an extra subject. |
| 2. Test foundation | Verified | The offline tests cover successful photo, facecam and batch payloads, along with imports that avoid network initialization. |
| 3. Clean Code | Verified | Shared result formatting and publishing replaced duplication. Score boundary tests and Ruff passed. |
| 4. Dependency injection | Implemented | Both entry points construct an injected use case. NATS handlers and gRPC handlers have offline tests. Full service wiring with live dependencies remains pending. |
| 5. Resource lifecycle | Verified for the worker | Isolated JetStream confirmed that an in-flight result publishes during graceful drain and the input is acknowledged. |
| 6. Architecture boundaries | Verified | Temporary images use a context manager. Offline tests cover distinct paths and cleanup on failure. |
| 7. Delivery reliability | Implemented, rollout blocked | Offline tests cover failure handling and repeat writes. Broker redelivery and downstream deduplication still need verification. |
| 8. Async and performance | Implemented, benchmark pending | A slow fake inference left the event loop responsive. Actual throughput, memory and redelivery under load are unmeasured. |
| 9. Input validation and logging | Implemented, deployment settings pending | Input boundaries and structured business, retry and debug logs have offline coverage. Confirm deployment limits, host allowlist and access controls. |
| 10. CI/CD and documentation | Implemented and checked locally | The Docker image, offline test gate and quality commands passed locally. The hosted release workflow remains unverified. |

## Pre-refactor code review

These findings describe the starting point. File and line references in this section refer to the pre-refactor implementation.

**Keep the structure.** The worker already has three recognizable entry points. Recognition and vector queries live in separate modules. The batch dataclasses give the code a useful vocabulary. Keep these boundaries and the existing dependencies.

**Clean up the path through them.** The biggest maintenance cost is figuring out what a return value means. Here is one concrete example from [ai_usecase.py](../../../internal/usecase/ai_usecase.py).

| Step | Current behavior if a photo upload fails |
| --- | --- |
| `process_photo_usecase`, lines 285–330 | Catches the upload error, continues building metadata and can return a failure tuple instead of the expected dictionary. |
| `process_photo_task`, lines 337–377 | Tries to read dictionary keys from the tuple, catches another exception and returns another failure tuple. The original cause is obscured. |
| `download_and_process_photo_task`, lines 153–167 | Awaits the task and ignores its return value. |
| `AIUseCase.process_photo`, lines 30–35 | Returns success. |
| [Worker](../../../app_main/worker/main.py), lines 93–118 | Logs success and acknowledges the message. The user may never receive a result. |

Other findings, in order of practical impact:

- **Startup can destroy data.** A subject mismatch calls `delete_stream` at worker line 52. Fix this independently of the larger cleanup.
- **Debugging can expose data.** The use-case module has 68 print calls and 12 broad exception handlers. Line 230 prints full vectors. Other paths print URLs and entire result payloads. Keep stage durations and error categories.
- **Three copies can drift.** There are three download loops, three nearly identical [publish functions](../../../internal/publisher/jetstream.py), and repeated match serialization. The batch-only flags are an intentional difference.
- **Imports do real work.** [MinIO configuration](../../../internal/config/minio_config.py) contacts storage and may create a bucket during import. The publisher reads its URL before the entry points finish loading configuration. This obstructs isolated tests.
- **Async names hide blocking work.** Requests, inference, Milvus calls and uploads run inline. Measure event-loop delays before increasing concurrency. Concurrent jobs currently share ID-derived paths and process-wide dependencies.
- **Old code misleads readers.** Celery configuration is entirely commented out. The use case imports an unused photo RPC adapter and reports timing for a call it never makes. The separate inbound gRPC API has a real coroutine bug. Removing adapter imports does not repair that API.

## Global constraints

- Keep input and output subjects, durable names, JSON keys and types, object key format, score levels, creator exclusion and the five-hit limit. Preserve empty results for valid images without faces.
- No new framework, schema migration, model change or automatic replay. Do not edit generated protobuf files. Use synthetic fixtures and isolated dependencies.
- Separate behavior fixes from code moves. Run commands from the repository root with the project environment active.

## File map

| Files | Responsibility after cleanup |
| --- | --- |
| `app_main/worker/main.py` | Stream checks, input parsing and one delivery decision per job |
| `app_main/web/main.py`, `internal/config/minio_config.py`, `internal/dependency.py` | Explicit configuration and client initialization |
| `internal/usecase/ai_usecase.py` | Three workflows, with one shared photo processor |
| New `internal/usecase/results.py` | Pure match and result formatting, including similarity levels |
| New `internal/services/image_files.py` | Download and temporary file lifetime |
| `internal/services/face_recognizer_service.py`, `internal/repository/ai_repository.py` | Detection and vector operations with visible failures |
| `internal/publisher/jetstream.py` | One JSON publish operation |
| New `tests/test_*.py` | Offline regression tests with fake clients and fixed IDs and timestamps |

## Implemented design

- `AIUseCase` receives its recognizer, repository, storage client, image file service and publisher from startup. The worker reuses these instances for the life of the process. The gRPC process constructs its own dependencies and opens a separate NATS connection for each result.
- The worker serializes image jobs and uses `asyncio.to_thread` to keep synchronous work off the event loop. It requests acknowledgment extensions while jobs wait or run. Job subscriptions drain before the shared NATS connection closes.
- The worker acknowledges after successful publication. A failed batch produces no aggregate success event. Writes completed before the failure can survive and repeat on redelivery. Malformed JSON and rejected input terminate delivery.
- Subjects, durable names, JSON fields, Milvus schema, object key format, the InsightFace `buffalo_l` model and matching rules were preserved. The workflow builds on Debian Bookworm with Python 3.11 and runs the test suite before pushing an image.

## Remaining rollout checklist

- [ ] **Validate replay behavior.** In isolated JetStream, interrupt publication after an object upload. Observe redelivery of the same stream sequence. Count repeat vectors, objects, result events and user-visible links. Repeat with a failed second batch item and agree with downstream owners on deduplication and failed-batch handling before shared deployment.
- [ ] **Check existing durable settings in place.** Verify `MaxAckPending=1` and an acknowledgment window compatible with acknowledgment extensions. Preserve each durable's delivery position. Confirm the new input limits and image host allowlist against producer payloads. See the [operations guide](../../operations.md#delivery-and-troubleshooting).
- [ ] **Run the integrated smoke tests.** Exercise both upload orders against isolated NATS, Milvus and MinIO using the real recognizer. Check reported matches, stored vectors, annotated objects and failed-job behavior. Verify networked gRPC and Consul discovery if the server is deployed. See the [smoke test](../../operations.md#smoke-test).
- [ ] **Benchmark representative load.** Record cold start and warm runs separately. Measure processing latency, event-loop delay, peak memory and redelivery for single photos, facecams and batches. Check that shutdown completes within the configured grace period under load.
- [ ] **Review deployment controls.** Confirm storage and gRPC transport protection, image origin restrictions and data retention ownership. Decide which processing counts need metrics beyond the current structured logs. See [logging configuration](../../operations.md#logging).
- [ ] **Exercise the hosted release gate.** In a non-deploying workflow run, verify a failing check blocks the image push. Restore the passing check and validate the green path without deploying. Use the [release and rollback notes](../../operations.md#containers-and-releases).

## Separate product decisions

| Decision | What to resolve |
| --- | --- |
| Milvus keys and repeated matches | Define how multiple faces, replacement references and legitimate resubmissions should coexist before migrating vector keys. |
| Matching scope, threshold and result limits | Evaluate changes against labeled examples in both upload orders because they affect which photos users discover. |
| gRPC support | Confirm active clients and operational ownership before deciding whether to keep the interface long term. |
| Parallel inference | Use the benchmark to decide whether additional concurrency improves throughput while preserving model and client safety. |
