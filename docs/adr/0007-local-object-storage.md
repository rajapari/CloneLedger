# 0007: SeaweedFS replaces MinIO in the local stack

**Status:** accepted, 2026-12-17. Changes sections 4.2 and 14 of the architecture.

**Context.** The architecture names MinIO for local object storage. The MinIO repository was
archived in April 2026, and its images can no longer be pulled from Docker Hub or Quay, so
`make up` fails.

**Decision.** The local stack runs SeaweedFS, which is Apache-2.0 licensed and maintained, through
its S3 API on port 8333. The architecture's requirement stays: object storage is S3-compatible.

**Consequences.** Code must use the plain S3 API and nothing specific to one product. Deployments
use the S3-compatible service of the cloud provider, so this choice affects development and CI
only.
