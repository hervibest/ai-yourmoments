# Known issues and verification criteria

[Overview](../README.md) · [Integration contracts](contracts.md) · [Operations](operations.md)

These findings come from source inspection. Priorities are recommendations based on the potential impact. The checks below describe how to verify future fixes. They are not reports of production incidents or completed tests.

## Address before using shared infrastructure

### Stream deletion

**Impact.** Starting a worker can discard queued jobs and consumer state.

**Evidence.** [`AISubscriber._ensure_stream_exists`](../app_main/worker/main.py) compares subject sets. On a mismatch it calls `delete_stream("AI_STREAM")` before trying to update the deleted stream. Recreating it cannot restore the previous contents.

**Recommended fix and check.** Fail startup with a clear mismatch report and manage stream changes separately. On an isolated stream with an extra subject and a pending job, verify both survive startup and restart.

### False success

**Impact.** A job can disappear from the pending queue without producing a usable result. Blind retries can create duplicate matches and objects.

**Evidence.** All three [AIUseCase methods](../internal/usecase/ai_usecase.py) return `(True, "")` after awaiting helpers. Helpers catch errors or return failure values that callers discard. The [worker](../app_main/worker/main.py) acknowledges that success. Facecam processing also catches individual face errors and can still set `is_processed` to true. The photo search can return an empty list after a database error.

**Recommended fix and check.** Propagate failures through each layer and distinguish a valid empty search from a failed query. Make repeat processing safe before relying on retries. Simulate a failed download, unavailable Milvus, rejected upload and failed result publication separately. Verify each produces an observable failure without a success acknowledgment. Replay a completed job and check for duplicate links and files.

### Data exposure

| Evidence | Risk | Recommended check |
| --- | --- | --- |
| [Use cases](../internal/usecase/ai_usecase.py) print embeddings, identifiers, URLs and payloads | Logs can contain biometric data and signed links | Remove sensitive values and inspect logs from successful and failed jobs. |
| [Dockerfile](../Dockerfile) uses `COPY . .`. There is no tracked `.dockerignore`, and [.gitignore](../.gitignore) ignores that file. | A local build can include private environment files or stored images | Restrict the build context and verify a dummy secret file is absent from image layers. |
| [MinIO client](../internal/config/minio_config.py) uses plaintext and [gRPC](../app_main/web/main.py) binds an insecure port | Data may cross an unprotected connection | Review network boundaries, transport protection and access controls before exposing either service. |
| [Downloads](../internal/usecase/ai_usecase.py) accept supplied URLs and derive temporary paths from IDs. [Queries](../internal/repository/ai_repository.py) interpolate creator IDs. | Untrusted input can direct requests, affect file paths or change filter behavior | Restrict publishers and image sources. Validate IDs, redirects, file sizes and types. Verify invalid jobs are rejected before side effects. |

The worker has no end-to-end retention or user deletion workflow. Define who removes source images, temporary files, vectors, processed objects, events, logs and downstream matches. A cleanup test should trace a single user across those locations.

## Correctness and integration

### gRPC processing

The synchronous [AIHandler](../internal/delivery/grpc/ai_handler.py) methods unpack the return of async [AIUseCase](../internal/usecase/ai_usecase.py) methods without awaiting them. The return is a coroutine, so unpacking fails before processing runs. The [server](../app_main/web/main.py) can still report `SERVING`.

Align the server and handler execution model or formally retire the interface. If retained, call all three RPCs with successful and failing fixtures. Verify the use case actually executes, returned status reflects the outcome and successful jobs produce their expected events.

### Incomplete batches

[`process_photo_bulk_usecase`](../internal/usecase/ai_usecase.py) skips items that explicitly return failure. The payload builder always uses `SUCCESS`. In another failure path, `process_photo_usecase` returns a tuple where its wrapper expects a dictionary. The wrapper marks that tuple successful and later indexing can abort the entire batch.

Define partial success behavior and report failed IDs. Test a mixed batch, an all-failed batch and an empty batch. Account for every input ID and ensure a consumer can distinguish all three outcomes.

### Multiple faces and resubmissions

The [Milvus schema](../internal/repository/ai_repository.py) uses only `photo_id` or `user_id` as the primary key while inserting once per detected face. Different faces can share a key. The code supplies no explicit replacement policy or match deduplication. The exact visibility of repeated keys needs an integration test.

Decide whether to keep multiple reference vectors and how to identify each photo face. Test a two-person photo, two facecams for the same user and a repeated job. Verify both intended faces remain searchable and downstream links follow the agreed duplicate policy.

### Image handling

[Download helpers](../internal/usecase/ai_usecase.py) have no explicit timeout and continue after a non-200 response. Predictable filenames and cleanup only on success can leave stale files for later attempts. [FaceRecognizer](../internal/services/face_recognizer_service.py) returns two values on an exception while callers unpack three. A processed JPEG can also inherit a non-JPEG filename.

Use isolated temporary files with guaranteed cleanup, enforce download limits, surface decoding errors and align extensions with encoded bytes. Test a timeout, a missing URL, corrupt data, a PNG and two jobs sharing an ID. Verify no stale image is processed and no temporary files remain.

## Operations and maintenance

| Finding | Suggested verification |
| --- | --- |
| The [worker](../app_main/worker/main.py) runs synchronous HTTP, inference and storage calls in async callbacks. Bulk items run sequentially. The queue group argument is commented out. | Measure callback latency, connection health and redelivery under realistic batches. Verify consumer ownership before adding replicas. |
| The [publisher](../internal/publisher/jetstream.py) connects for each result and drains only on success. The worker can exit its loop when disconnected. | Interrupt NATS during a publish and verify connection cleanup, restart behavior and job recovery. |
| The [Makefile](../Makefile) proto targets emit into `internal/` while callers import `internal.pb`. Checked-in gRPC modules use relative imports. | Regenerate in a clean checkout and check output locations, imports and RPC compatibility before replacing stubs. |
| [The model probe](../app_main/web/test.py) prints paths without assertions. The [release workflow](../.github/workflows/release-dev.yml) deploys without tests. | Add automated contract and failure-path checks, then run the [smoke test](operations.md#smoke-test) in an isolated environment. |

## Product questions

1. Should matches span unrelated events, and should the same creator always be excluded? The current query filters only by creator inequality.
2. Should a facecam with zero or multiple faces be rejected? What happens to previous reference images when someone submits a replacement?
3. What false-match rate is acceptable for showing a candidate photo? The repository contains no evaluation data establishing the accuracy of the 0.30 cutoff or the nine levels.
4. Who authorizes access to a matched photo, handles incorrect matches and owns consent, retention and deletion requests?
