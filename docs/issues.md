# Known issues and verification criteria

[Overview](../README.md) · [Integration contracts](contracts.md) · [Operations](operations.md)

## Addressed in the refactor

### Stream deletion

Startup refuses a subject mismatch without changing existing messages or the stream. Offline tests cover mismatch, missing stream and permission denial.

### False success

The worker acknowledges after result publication. Offline tests cover upload, search and publication failures. An isolated JetStream test covered publication and acknowledgment during shutdown. A broker interruption and replay test remains pending.

### gRPC processing

The handlers execute the async use case before forming a response. All three handlers have offline checks. Live gRPC and Consul integration remains unverified.

## Open issues

### Data exposure

Worker diagnostics now omit job contents and the Docker context excludes local secrets. MinIO supports configurable TLS. The gRPC endpoint still uses insecure transport. Keep it behind an approved network boundary. The worker has no cross-system retention or user deletion workflow. Assign responsibility for images, vectors, logs, events and downstream matches.

### Incomplete batches and replay

A failed item prevents an aggregate success event. Earlier photos may already have stored vectors and objects. Redelivery can repeat those writes and create duplicate downstream matches. Before rollout, exercise publish timeouts on isolated JetStream and confirm the downstream duplicate policy.

### Multiple faces and resubmissions

The [Milvus schema](../internal/repository/ai_repository.py) uses only `photo_id` or `user_id` as the primary key while inserting once per detected face. Different faces can share a key. The code supplies no explicit replacement policy or match deduplication. The exact visibility of repeated keys needs an integration test.

Decide whether to keep multiple reference vectors and how to identify each photo face. Test a two-person photo, two facecams for the same user and a repeated job. Verify both intended faces remain searchable and downstream links follow the agreed duplicate policy.

### Image handling

Downloads use isolated temporary paths, timeouts and size limits. Processed JPEG bytes still use the original filename extension to preserve the object key contract.

## Operations and maintenance

Benchmark a representative warm batch with the intended model provider. Check shutdown, redelivery and peak memory on isolated services before promotion. The [Makefile](../Makefile) still emits regenerated stubs into `internal/` while runtime imports use `internal.pb`. Verify regeneration paths in a clean checkout before changing the stubs.

## Product questions

1. Should matches span unrelated events, and should the same creator always be excluded? The current query filters only by creator inequality.
2. Should a facecam with zero or multiple faces be rejected? What happens to previous reference images when someone submits a replacement?
3. What false-match rate is acceptable for showing a candidate photo? The repository contains no evaluation data establishing the accuracy of the 0.30 cutoff or the nine levels.
4. Who authorizes access to a matched photo, handles incorrect matches and owns consent, retention and deletion requests?
