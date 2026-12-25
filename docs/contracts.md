# Integration contracts

[Overview](../README.md) · [Worker setup](operations.md) · [Known issues](issues.md)

## JetStream jobs

Use UTF-8 JSON. Subject names and field names are case-sensitive. The [worker](../app_main/worker/main.py) reads the fields shown below by key. Use strings for IDs, filenames and URLs. Supply an image URL reachable from the worker without extra request headers. The examples use reserved placeholder hosts.

| Input subject on `AI_STREAM` | Result subject | Correlation field in result |
| --- | --- | --- |
| `AI.PHOTO.PROCESS` | `ai.single.photo` | `photo_detail.photo_id` |
| `AI.FACECAM.PROCESS` | `ai.single.facecam` | `facecam.user_id` |
| `AI.BULK_PHOTO.PROCESS` | `ai.bulk.photo` | `bulk_photo.id` and each `photo_detail.photo_id` |

The [publisher](../internal/publisher/jetstream.py) expects JetStream coverage for the three result subjects. Configure a separate stream for them. Adding them to `AI_STREAM` causes the worker to refuse startup.

### Single photo

```json
{
  "photo_id": "photo-42",
  "creator_id": "photographer-7",
  "url": "https://images.example/finish.jpg",
  "original_filename": "finish.jpg"
}
```

### Facecam

```json
{
  "user_id": "runner-11",
  "creator_id": "account-11",
  "url": "https://images.example/reference.jpg"
}
```

`user_id` identifies the person associated with the reference. `creator_id` controls search exclusion. Preserve the upstream meaning of both IDs. Confirm who owns each value before integrating.

### Batch

```json
{
  "bulk_photo_id": "batch-8",
  "creator_id": "photographer-7",
  "photos": [
    {
      "id": "photo-43",
      "collection_url": "https://images.example/finish-2.jpg",
      "original_filename": "finish-2.jpg"
    }
  ]
}
```

All items inherit the batch creator. The worker requires `id` and `collection_url` per item. It ignores `compressed_url` even though the internal model and protobuf support it. A batch publishes a single aggregate event. Compare the IDs returned with the submitted list before marking the batch complete.

## Result events

The following illustrative `ai.single.photo` result shows the full shape built by the [use case](../internal/usecase/ai_usecase.py). Generated IDs are ULIDs. The original photo ID is preserved separately.

```json
{
  "photo_detail": {
    "id": "01J00000000000000000000001",
    "photo_id": "photo-42",
    "file_name": "finish_01J00000000000000000000002.jpg",
    "file_key": "photo/photo-42/processed/finish_01J00000000000000000000002.jpg",
    "size": 182304,
    "type": "",
    "checksum": "",
    "width": 0,
    "height": 0,
    "url": "demo/photo/photo-42/processed/finish_01J00000000000000000000002.jpg",
    "your_moments_type": "YOU",
    "created_at": "2026-01-01T12:00:00+00:00",
    "updated_at": "2026-01-01T12:00:00+00:00"
  },
  "user_similar_photo": [
    {
      "id": "01J00000000000000000000003",
      "photo_id": "photo-42",
      "user_id": "runner-11",
      "similarity": 7,
      "created_at": "2026-01-01T12:00:00+00:00",
      "updated_at": "2026-01-01T12:00:00+00:00"
    }
  ]
}
```

- `url` contains `bucket/file_key`. Resolve it through your storage layer. It has no host, protocol or access token.
- `size` is the processed file size in bytes. Type, checksum and dimensions are placeholders.
- `user_similar_photo` can be empty, or contain repeated user/photo pairs. There is no match-level face index. Generated IDs can change on replay.

An `ai.single.facecam` result uses the same match array. Here the reference was processed with no reported matches.

```json
{
  "facecam": {
    "id": "01J00000000000000000000004",
    "user_id": "runner-11",
    "is_processed": true,
    "updated_at": "2026-01-01T11:59:00+00:00"
  },
  "user_similar_photo": []
}
```

An `ai.bulk.photo` result wraps each photo result in `bulk_user_similar_photo`. Every element has the same two keys as a single photo result. Each match also includes `is_wishlist`, `is_resend`, `is_cart` and `is_favorite`, defaulting to false. The following example represents an empty submitted batch. A failed item prevents publication of a success result. Earlier items may already have been written to storage.

```json
{
  "bulk_photo": {
    "id": "batch-8",
    "creator_id": "photographer-7",
    "bulk_photo_status": "SUCCESS"
  },
  "bulk_user_similar_photo": []
}
```

## Matching rules

For each detected face, the [repository](../internal/repository/ai_repository.py) excludes equal creator IDs and filters cosine scores below 0.30. A photo queries up to five profile hits. A facecam queries up to 50 photo hits and the use case considers only the first five qualifying hits. These limits apply per face, before any downstream deduplication.

The published `similarity` is an integer level. Read the table as inclusive lower bounds. For example, 0.45 maps to 7 and exactly 0.46 maps to 8. A level of 9 does not mean 90% confidence.

| Level | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Minimum score | 0.30 | 0.32 | 0.34 | 0.36 | 0.38 | 0.40 | 0.43 | 0.46 | 0.50 |

## gRPC surface

The [AI proto](../internal/pb/ai.proto) declares service `ai.AiService`. All three responses contain `int64 status` and `string error`. The [handlers](../internal/delivery/grpc/ai_handler.py) return payload status 200 after publication, 400 for rejected input or 500 for processing or publication failure.

| Method | Request fields |
| --- | --- |
| `ProcessPhoto` | `id` (photo), `creator_id`, `url`, `original_filename` |
| `ProcessFacecam` | `id` (user), `creator_id`, `url` |
| `ProcessBulkPhoto` | `process_bulk_ai` with `id` and `creator_id`, repeated `process_ai` with `id`, `compressed_url`, `collection_url` and `original_filename` |

The [photo proto](../internal/pb/photo.proto) describes a separate downstream service. Its messages are not the JSON contract above.
