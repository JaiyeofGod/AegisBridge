# Infrastructure helpers

Local data-plane services are defined in the repository root `compose.yaml`.

- PostgreSQL 18
- Valkey (Redis-compatible)
- SeaweedFS `weed mini` S3 API on `127.0.0.1:8333` (`chrislusf/seaweedfs:4.48`)

`compose.selfhosted.yaml` runs the complete local application stack and uses SeaweedFS as the default private object store. Cloudflare R2 remains optional for hosted deployments. See ADR-010, ADR-021, and ADR-022.
