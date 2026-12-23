# ADR-022 — Local-only operation and native distribution

**Status:** Accepted product direction (implementation pending)  
**Date:** 2026-12-17

## Decision

AegisBridge will be an installable, owner-controlled platform for home, research and organizational use. All central services, secrets, keys, evidence, logs, intelligence, models and backups remain on the local computer/VM or user-selected local storage. The only runtime network peers outside the host are explicitly enrolled devices and authorized sensors on the user's local network. Loopback/private container networks by default; opt-in LAN bindings, narrow firewall policy and authenticated encrypted transport; never expose management interfaces publicly. No cloud service, relay, public hosted demo, external account, phone-home, automatic Internet feed, telemetry or outbound upload. No remote command/control functionality implied by the RustDesk-inspired installation experience.

Keep the React/FastAPI architecture, native shell/launcher and local service orchestration. Provide native install artifacts for Windows/macOS/Linux, with guided first-run setup, explicit elevation, supported resource/virtualization checks and verified complete offline dependencies. Installation and updates must support offline import of versioned packages with signed manifests/checksums, rollback, local backups and safe uninstall. Separate offline artifact acquisition from installed runtime. Intelligence snapshots and research data are manually obtained separately and verified on import. No outbound request disclosing local CVEs, assets, identifiers, logs or secrets.

Household network monitoring requires a supported router/export, authorized sensor or network mirror to observe traffic beyond a single endpoint. No arbitrary whole-network visibility guarantee, silent configuration or TLS interception. Discovered devices are not automatically enrolled; owner authorizes each monitored endpoint. Keep collection minimal.

GitHub is a development tool only: hosted runners may test disposable fixtures and verify public package bytes. Production/runtime does not depend on GitHub; never put installation secrets or real monitoring data in hosted CI.

## Consequences

Supersedes public Render hosting (ADR-009), R2 hosted evidence (ADR-010), outbound cloud lab bridge (ADR-012), and any conflicting earlier deployment/optional online integration instructions. SeaweedFS local S3-compatible storage and existing PostgreSQL/Valkey remain. Existing code, historical ADRs and hosted templates may still contain legacy paths; do not use them as release deployment instructions. Disable/remove cloud/online runtime paths, migrate to offline imports, and prove WAN-denied installation and operation before release. The current source-based launcher and native endpoint scripts are previews: they initially download packages/images; native **application** installers and offline bundles are not yet complete.

Acceptance and phase exit gates are in [ROADMAP.md](../project/ROADMAP.md). Current evidence and pending gates are in [PROJECT_STATUS.md](../project/PROJECT_STATUS.md).
