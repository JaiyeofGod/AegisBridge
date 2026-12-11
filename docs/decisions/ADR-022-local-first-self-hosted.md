# ADR-022 — Local-first self-hosted deployment

**Status:** Accepted  
**Date:** December 11, 2026

## Context

AegisBridge already used local PostgreSQL, Valkey, and SeaweedFS during development, while
the documented production path assumed managed/cloud hosting and Cloudflare R2. That made
cloud infrastructure appear mandatory even though the application architecture does not
require it.

The project should be usable on a single workstation without recurring hosting costs and
without sending application state or evidence to a cloud provider.

## Decision

1. The primary supported deployment model is **self-hosted/local-first**.
2. `compose.selfhosted.yaml` runs the web, API, migration job, PostgreSQL, Valkey,
   SeaweedFS, Celery worker, and Celery Beat on one machine.
3. The browser uses a same-origin `/api` path through the Nginx web container.
4. PostgreSQL, Valkey, SeaweedFS, and the API are not published to the host by default.
5. SeaweedFS is the default self-hosted private object store through the existing
   S3-compatible storage abstraction.
6. Cloudflare R2, Coolify, Render, and other hosted targets remain optional deployment
   adapters, not application requirements.
7. External intelligence feeds are optional and disabled by default in the self-hosted
   template.
8. Wazuh remains a separate SIEM/lab system and is integrated only when explicitly
   configured.

## Consequences

### Positive

- No recurring cloud hosting or object-storage dependency is required.
- Data can remain on the operator's workstation.
- The same application storage interface works with SeaweedFS or R2.
- Another user can deploy AegisBridge with Docker Compose without creating cloud accounts.
- The cyber-range architecture remains isolated from the application runtime.

### Tradeoffs

- The operator owns backups, disk capacity, patching, availability, and local secret
  management.
- A loopback HTTP install does not use Secure cookies or HSTS; those protections remain
  required for public HTTPS production.
- Internet-backed intelligence features still require Internet access when enabled or
  manually invoked.

## Supersedes / modifies

- ADR-009 remains as an optional hosted deployment decision, not the primary runtime.
- ADR-010 remains valid for optional hosted object storage.
- ADR-021 is promoted from a development stand-in to the default self-hosted object store.
