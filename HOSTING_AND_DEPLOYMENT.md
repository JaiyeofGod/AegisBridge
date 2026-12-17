# AegisBridge local deployment and distribution

**Revised:** 2026-12-17 | **Authority:** ADR-022, MASTER_REQUIREMENTS.md, ROADMAP.md.

## Current preview vs target

The source-based launcher described in README.md currently requires Git, Python and Docker/Compose; first builds and managed Wazuh preparation fetch images and upstream software. Native endpoint scripts exist, but they are not native application installers. Do not claim that the current preview meets offline installation or zero-egress release requirements.

## Target architecture

- One owner-controlled computer/VM hosts UI/API, PostgreSQL, Valkey, SeaweedFS, worker/scheduler and optionally Wazuh/Suricata; internal service network and loopback UI by default.
- Private local credentials, recovery, certificates, evidence, reports, intelligence, models and backups; no hosted database, object storage, identity, telemetry, relay or license activation.
- Authorized LAN endpoints and sensors only, narrow explicit binds/firewall rules, authenticated transport, no public listening. No external intelligence requests, background downloads or CDN assets.
- Separate Demo and Live data/credentials; Demo synthetic and downloadable, never publicly hosted.

## Native app install experience

Windows MSI/EXE, macOS PKG/DMG and supported Linux installer packages. The wizard checks support/resources/virtualization and available storage, requests needed privileges explicitly, provisions local services, guides local account and recovery setup, offers optional managed Wazuh and displays health. Launch from desktop/start menu without Git or shell. Explain heavier monitoring prerequisites and offer reduced capability where hardware is insufficient. No automatic enrollment or remote execution.

Complete offline release bundles include all pinned software/images/dependencies, signed integrity manifest, license notices, supported platforms and rollback instructions. Verify before install, refuse tampered/corrupt/incomplete bundles, support local media transfer. No dependency downloads at installation or runtime. Users may acquire updates or intelligence packages separately and manually import them. Verify origin, version and integrity. No public update polling.

## Local lifecycle

Start/stop/status, private local configuration, backup and restore, explicit upgrade/rollback, retention limits, crash/reboot recovery, data-preserving uninstall and separately confirmed destruction. Verify local TLS and permissions. Real home monitoring remains restricted to owner-authorized LAN devices/sensors; supported router exports or mirror ports are needed for network visibility beyond endpoints.

## Test and release gates

Fresh offline installations on each supported OS/architecture; interrupted install/upgrade/rollback; account/recovery; local endpoint pairing, telemetry, vulnerability/sensor sync; WAN-denied operation and network traffic review; restore drill; local security, accessibility and performance tests. GitHub-hosted runners may test only disposable fixtures and public software bytes, never real data or secrets. Existing Render/R2 production artifacts and public launch runbooks are legacy and must not be deployed; remove/disable runtime egress paths before release. See ROADMAP phases 1 and 12.
