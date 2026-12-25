# Operating the YourMoments worker

[Overview](../README.md) · [Message examples](contracts.md) · [Known issues](issues.md)

## Before starting

Use an isolated development environment with disposable data. **Inspect `AI_STREAM` before starting the worker.** If it exists, its subjects must be exactly `AI.PHOTO.PROCESS`, `AI.FACECAM.PROCESS` and `AI.BULK_PHOTO.PROCESS`. A mismatch aborts startup without modifying the stream. Reconcile any mismatch before startup.

| Dependency | Preparation |
| --- | --- |
| NATS with JetStream | Allow input stream and consumer setup. Provision separate output coverage for `ai.single.photo`, `ai.single.facecam` and `ai.bulk.photo`. |
| MinIO | Supply an endpoint and credentials. Initialization checks the destination and tries to create it if missing. The photo path needs object write access. |
| Milvus | Allow collection and index initialization, loading, inserts and searches. Check existing schemas against the [storage table](../README.md#stored-data). |
| Model and files | Make InsightFace `buffalo_l` available and provide writable space in `/tmp`. Allow image downloads from the worker environment. |
| Consul | Required for the separate gRPC process to register. The JetStream worker does not register. |

With the NATS CLI configured for the intended development account, inspect streams with `nats stream ls` and `nats stream info AI_STREAM`. For a fresh account, the worker attempts to create the input stream. To provision a **new** result stream on that account, one interactive CLI example is below. Choose retention and storage limits appropriate for the test data.

```sh
nats stream add AI_RESULTS --subjects 'ai.single.photo,ai.single.facecam,ai.bulk.photo'
```

`AI_RESULTS` is an example name. Only the result subjects are fixed in code.

## Local setup

From the repository root, use Python 3.11 to match the [Dockerfile](../Dockerfile). Building native dependencies may require a compiler and CMake. The model check can download weights on first use.

```sh
python3.11 -m venv venv
. venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Fill in the root `.env` before starting. The copy command preserves an existing file. Keep credentials out of version control. The [template](../.env.example) contains blank settings. **Remove unused blank assignments or supply values** because an empty variable overrides a fallback and an empty numeric port can prevent startup.

| Setting | Value or fallback when absent |
| --- | --- |
| `NATS_URL` | `nats://localhost:4222` for both consumption and publication |
| `MILVUS_HOST`, `MILVUS_PORT` | `localhost`, `19530` |
| `MINIO_ENDPOINT` | Host and port such as `localhost:9000`, without a scheme. Set `MINIO_SECURE=true` for TLS. The default is `false`. |
| `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `BUCKET_NAME`, `REGION` | Supply storage credentials and bucket name. Set the region if needed by the deployment. |
| `GRPC_HOST`, `GRPC_PORT` | `0.0.0.0`, `50051` |
| `CONSUL_HOST`, `CONSUL_PORT` | `localhost`, `8500` |
| `CONSUL_TTL`, `CONSUL_DEREGISTER_AFTER` | `10s`, `1m`. Heartbeats run every five seconds. |
| `SERVICE_NAME` | `ai-svc-grpc` for registration and named health checks |
| `PHOTO_SVC_NAME` | `photo-svc-grpc` for the unused outbound adapter |

Both entry points load the repository-root `.env` before creating clients. The process environment takes precedence. Set `AI_IMAGE_HOSTS` to a comma-separated list of permitted hostnames for untrusted producers. With the allowlist configured, the worker rejects redirects. Combine it with network egress restrictions. Default limits are 32 MiB per download, 50 million pixels per image and 100 items per batch. Override them with `AI_IMAGE_MAX_BYTES`, `AI_IMAGE_MAX_PIXELS` and `AI_BATCH_MAX_ITEMS`. IDs allow letters, digits, periods, underscores and hyphens with at most 50 ASCII characters. Review current producer inputs before rollout.

```sh
make test-server
make start-worker
```

The first command loads the model on CPU and prints model paths. It does not start a server or test the pipeline. The worker selects CUDA only if ONNX Runtime advertises that provider. The [requirements](../requirements.txt) pin `onnxruntime`. Expect CPU execution by default.

Wait for three successful subscriptions before sending new jobs. Milvus, MinIO and the recognizer initialize before subscriptions start. The optional `make start-server` runs the [gRPC process](../app_main/web/main.py) with Consul. Its `SERVING` status checks neither the worker nor its dependencies.

Run `make test` for the offline regression suite. Install `requirements-dev.txt` and run `make quality` for formatting, lint and type checks.

## Smoke test

Run this in a fresh test environment after the worker subscribes. Use a permitted one-person JPEG at a URL the worker can fetch. Configure the NATS CLI for the same server and account as the worker. Start a live observer in another terminal first.

```sh
nats sub 'ai.>'
```

In a second terminal, replace the placeholder URL. Submit the facecam first.

```sh
IMAGE_URL='https://images.example/replace-me.jpg'
nats pub AI.FACECAM.PROCESS "{\"user_id\":\"demo-user\",\"creator_id\":\"demo-account\",\"url\":\"$IMAGE_URL\"}"
```

Wait for `ai.single.facecam` with `facecam.user_id=demo-user`. Verify a vector exists in `face_recognition` and is searchable. Then send the same image with a different creator ID in the same shell.

```sh
nats pub AI.PHOTO.PROCESS "{\"photo_id\":\"demo-photo\",\"creator_id\":\"demo-photographer\",\"url\":\"$IMAGE_URL\",\"original_filename\":\"demo.jpg\"}"
```

Check all three outcomes.

1. Observe `ai.single.photo` with `photo_detail.photo_id=demo-photo`. For a detectable face and a visible reference vector, expect a match for `demo-user`.
2. Inspect the MinIO object at `photo_detail.file_key`. Confirm the box surrounds the intended face and the byte count equals `size`.
3. Check `kameramen_faces` for the photo ID. Repeat with fresh data in reverse order to verify that the **facecam** event now carries the match. For a batch, use the [batch example](contracts.md#batch) and compare all returned photo IDs.

Use fresh IDs for subsequent runs. Replays can create duplicate records and additional objects. Dispose of test data using the environment's storage procedures.

## Delivery and troubleshooting

The [subscriber](../app_main/worker/main.py) requests durable consumers named `AI_PHOTO_CONSUMER_V1_DURABLE_V4`, `AI_FACECAM_CONSUMER_V1_DURABLE_V4` and `AI_BULK_PHOTO_CONSUMER_V1_DURABLE_V4`. New consumers request new messages only, explicit acknowledgments, one outstanding message per durable and at most five deliveries. For existing durables, verify that `MaxAckPending` is 1 and adjust it in place if needed. This keeps buffered jobs from expiring before their callbacks start. Preserve the durable and its delivery position. The callback code requests these actions.

| Callback outcome | Photo or facecam | Batch |
| --- | --- | --- |
| Success | Acknowledge | Acknowledge |
| Use case returns false | Retry after 30 seconds | Retry after 60 seconds |
| Unexpected exception, including missing keys | Retry after 60 seconds | Retry after 120 seconds |
| Invalid JSON or rejected input | Terminate delivery | Terminate delivery |

The worker runs one image job at a time off the event loop and requests acknowledgment extensions while a callback waits or processes. Shutdown drains job subscriptions before the NATS connection. A failed batch can leave objects and vectors from earlier items. Redelivery can repeat those writes. Logs include the input stream sequence for correlation. No dead-letter publisher is configured.

| Symptom | Check first |
| --- | --- |
| No job received | Check case, stream subjects, account, subscription logs and `nats consumer ls AI_STREAM`. Verify publication happened after consumer creation. |
| Acknowledged but no event | Check result stream coverage, input URL response, image decoding, Milvus and MinIO. Look for partial writes before replaying. |
| Empty matches | Check face detection, creator IDs, opposite collection visibility, score threshold and search errors. |
| Batch incomplete | Compare input and output ID sets. Inspect the first missing item's download and processing logs. |
| gRPC health passes but jobs fail | Check configured storage, model availability, input validation and result stream coverage. |

## Logging

The worker and gRPC server write structured application events to standard error. Container log collectors can parse one JSON object per line. Framework and model startup can also emit their own output. Set these values in the process environment or the applicable Compose environment file.

| Setting | Default | Use |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | `DEBUG` adds stage durations and delivery details. `WARNING`, `ERROR` and `CRITICAL` narrow output to increasingly severe events. |
| `LOG_FORMAT` | `json` | Use `text` for readable key-value output during local debugging. |

```sh
LOG_LEVEL=DEBUG LOG_FORMAT=text make start-worker
```

For product reporting, filter `category=business` and `event=matching_result_published`. The event counts processed photos, processed facecams, photos with at least one match and match records. An empty result records a match count of zero. A batch emits one event with aggregate counts after its result is published. Match records can repeat across faces, so treat these values as operational counts. Deduplicate worker redeliveries by correlation ID before counting completed jobs. Separate client submissions can still represent duplicates, and publication does not confirm that the gallery displayed the photos.

For troubleshooting, search by `correlation_id`. Worker records use the input stream name and sequence, so they can be correlated across redeliveries. The optional gRPC server generates a UUID per request. At `DEBUG`, stage events report duration in milliseconds for download and validation, recognition, matching, upload and publication as applicable. Warning events report rejected jobs, retry requests and failure categories. Application events omit image URLs, filenames, user and photo IDs, biometric vectors, payloads and raw dependency exceptions even at `DEBUG`.

## Containers and releases

All three Compose files use an existing external `backend` network and `.env.development`. Use dependency hostnames reachable from inside the container. None of these files starts the full dependency stack. Mapping port 50051 does not launch gRPC.

- [Local Compose](../docker-compose.yaml) builds from the current directory. The tracked `.dockerignore` excludes local environment files, models and volumes.
- [Development release Compose](../docker-compose.dev.yaml) pulls `ghcr.io/hervibest/ai-svc:${APP_VERSION}`. [Alternate Compose](../docker-compose.development.yaml) uses `hervipro/ai-yourmoments:latest`.
- [Release Dev](../.github/workflows/release-dev.yml) runs on tags matching `*-dev.*`. It pushes the tagged image, updates the VPS `.env` value for `APP_VERSION`, pulls and recreates the stack, then prunes dangling images. The VPS needs its Compose file and runtime environment in place. The workflow runs the offline tests in the built image before pushing. Verify subscriptions and a test result after deployment. To roll back the image, restore a known working tag and redeploy the same Compose file. This does not undo data writes.

The [standalone Milvus helper](../standalone_embed_dev.sh) is separate from Compose. Its `delete` action removes the working directory's entire `volumes` tree and two configuration files. Avoid it when troubleshooting.
