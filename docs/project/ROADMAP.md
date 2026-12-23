# AegisBridge — Standard product roadmap

**Version:** 3.0 | **Revised:** December 17, 2026  
**Authority:** [Master requirements](MASTER_REQUIREMENTS.md) and [local-only distribution decision](../decisions/ADR-022-local-only-distribution.md).  
**Tracking:** [Project status](PROJECT_STATUS.md). This roadmap supersedes the original 0–24 phase numbering without dropping its applicable requirements.

## Product direction

AegisBridge is a private, self-contained security platform for households, researchers and organizations. The user owns the installation, accounts, storage and monitoring data. One local computer (or a VM on it) hosts the platform; explicitly authorized devices and sensors on the same local network may report to it. No cloud service, public endpoint, external identity provider, relay, subscription, telemetry or internet connection is required for installed operation. The native installation experience should be as straightforward as installing a normal desktop application, inspired by RustDesk's convenience, not its interface or remote-access infrastructure.

Demo is isolated synthetic data; Live is actual locally collected data. Never mix them. Wazuh remains the authoritative telemetry system. AegisBridge is not a second SIEM.

## Standard phases

| Phase | Focus | Status at baseline |
|---|---|---|
| 1 | Local foundation, account recovery and application installation | Foundation operational; native/offline installer pending |
| 2 | Endpoint onboarding and asset inventory | Advanced preview; acceptance pending |
| 3 | Live monitoring, synchronization and reliability | In progress |
| 4 | Home network security and isolated cyber range | Planned |
| 5 | Vulnerabilities and offline threat intelligence | Partial foundations; offline migration pending |
| 6 | Detection engineering and SOC | Partial foundations |
| 7 | Incident response and DFIR | Partial foundations |
| 8 | GRC and risk management | Partial foundations |
| 9 | Identity and access governance | Partial foundations |
| 10 | Research, datasets and local ML | Partial foundations |
| 11 | Secure development and application assessment | Partial foundations |
| 12 | Local release, resilience and production readiness | Planned |

Status is not a certification: a phase closes only when all mandatory checkpoints and its exit gate have evidence. Existing modules may be implemented without being accepted. Finish all Phase 1 exit gates before resuming Phase 2 or Phase 3 implementation. Prior preview work remains recorded.

## Phase 1 — Local infrastructure, authentication and native application installation

- [x] Local React/FastAPI, PostgreSQL, Valkey, SeaweedFS, worker and scheduler deployment; separate Demo/Live.
- [x] Local first-time administrator/organization setup and local account recovery foundation.
- [x] Managed Wazuh provisioning and connection demonstrated in the Kali lab.
- [x] Local desktop launcher preview: bundled workspace selector and loopback-only navigation, no hosted URL override.
- [x] Graphical setup preview: verified application images, local account creation, recovery file and service checks (existing local Docker required; final packaging/acceptance separate).
- [x] Verified local prerequisite installer invocation preview, graphical workspace lifecycle and application backup/restore implementation (acceptance separate).
- [x] Linux disconnected Wazuh media, local certificate generation and graphical worker connection preview (offline vulnerability feeds and full acceptance separate).
- [x] Unsigned native setup package implementation: Windows EXE, macOS DMG and Linux DEB, with graphical lifecycle controls. Production signing and physical acceptance remain separate.
- [ ] Native **application** installer: Windows MSI/EXE, macOS PKG/DMG, supported Linux packages; desktop icon/launcher, graphical setup and start/stop/status.
- [ ] Guided prerequisites/resource checks, explicit elevation, supported virtualization/runtime, local credentials and database initialization, service readiness and actionable recovery. No Git/Python/terminal required of ordinary users.
- [x] Application-image transfer preview: explicit tags, separately trusted manifest digest, archive/platform/configuration checks, local daemon, conflict rejection and offline cached startup.
- [ ] Versioned offline bundles with all required runtime images, software, dependencies and verification material; no first-run image pull, CDN, license activation or external font.
- [ ] Local secure upgrades, rollback, backup and data-preserving uninstall; explicitly choose destructive removal.
- [ ] Verify fresh installations, first sign-in and recovery on supported OS/architecture combinations, disconnected from WAN.

**Exit gate:** a new user can install, open, configure, recover and update the app offline without developer assistance, on each claimed platform.

## Phase 2 — Endpoint onboarding and asset inventory

- [x] Kali and Windows 10 agents manually enrolled over authorized lab network, observed active; inventory sync demonstrated.
- [x] Native endpoint setup scripts for Windows, macOS and Linux with pinned vendor package verification, consent and local key validation (automated fixtures).
- [x] Inventory discovery from enrolled Wazuh agents and device freshness/health foundations.
- [ ] Package endpoint installers and guided pairing using local approval, private key transfer, explicit consent and verified bundled agent bytes; remove need for internet checkout/download on endpoint.
- [ ] Paginate agent inventory beyond 1,000 records; test completeness, deduplication, stale/unknown/active states, identity collisions and restricted access.
- [ ] Readiness, retry/re-enrollment, revocation/decommissioning and lost-device lifecycle; no remote command execution or silent installation.
- [ ] Real fresh native Windows, Linux and macOS endpoint onboarding with real status/asset appearance; test unauthorized attempts.

**Exit gate:** an authorized local device can be enrolled via supported native workflow, appear once in Asset Inventory, show correct health, and be safely removed; no key or data egress.

## Phase 3 — Monitoring, synchronization and reliability

- [x] Real Kali endpoint alerts ingested; three Wazuh index checks passed in lab; Windows agent active.
- [x] Inventory and vulnerability periodic sync preview; health/freshness history, SOC metadata recovery, offline cached restart, durable vulnerability pagination (1,251-record disposable fixture).
- [ ] Alert pagination and durable checkpoints under backlog/overlap; preserve analyst state and isolate Demo.
- [ ] Recover automatically and safely from reboot, temporary outage, network loss, stale monitoring indices and interrupted jobs; explain skipped/failed vs genuine zero findings.
- [ ] End-to-end latest-commit acceptance: native endpoints, asset lifecycle, real endpoint health, benign authentication events/alert attribution, vulnerability sync, restart and offline operation. No real data in CI.
- [ ] Verify all tests, push/PR workflows and local acceptance before merging.

**Exit gate:** reliable, attributable live monitoring without silent data loss; loss/recovery tested on the real local lab.

## Phase 4 — Home network monitoring and cyber range

- [ ] Explicit network/interface authorization; private LAN discovery for PCs, phones, IoT and routers, only selected subnets; distinguish discovered vs managed devices.
- [ ] Supported router/gateway or local sensor integration (flow logs, DNS resolver logs, DHCP/ARP, mirror/TAP as available); no silent router changes, TLS interception or arbitrary traffic visibility claims.
- [ ] Local Suricata network detections, traffic summaries, anomaly/unknown device alerts, DNS security and practical recommendations.
- [ ] Respect network segmentation and guest Wi-Fi isolation; metadata-first collection, retention limits, opt-in capture and no credential/content collection by default.
- [ ] Isolated Windows/Linux/Kali cyber range, documented default-deny zones, authorized defensive test events; no offensive use of unrelated devices.

**Exit gate:** a supported home LAN/sensor and isolated lab show attributable network activity and alerts; no WAN telemetry, out-of-scope scanning or unauthorized capture.

## Phase 5 — Vulnerability management and offline intelligence

- [ ] Verified local import of versioned NVD, CISA KEV, EPSS, ATT&CK, OSV and optionally IOC snapshots; licensing, provenance, source date, integrity/signature checks, staleness and offline re-import. Users obtain files separately; no queries/upload of tracked CVEs, indicators or inventory.
- [ ] Disable/remove legacy live external feed calls in distributed runtime; retain local Wazuh finding synchronization.
- [ ] CVE/CVSS/EPSS/KEV enrichment, SSVC decision with analyst approval, asset context, remediation owners/due dates and reassessment; no invented score.
- [ ] Verify failed/poisoned/incomplete snapshot handling, deduplication and preserved existing state.

**Exit gate:** one complete enriched CVE and at least five synthetic/local remediation cases; verified offline imports and stale-data reporting.

## Phase 6 — Detection engineering and SOC

- [ ] Wazuh/Sysmon/Suricata telemetry and Sigma rule lifecycle, ATT&CK mapping and coverage, normalized correlation and suppression with provenance.
- [ ] Alert triage, ownership, investigation handoff, local metrics and analyst decisions.
- [ ] Maintain at least 12 detection rules and validate at least eight with authorized benign lab scenarios; evidence and version tracking.

**Exit gate:** documented detections demonstrably produce attributable alerts, with false-positive review and no requirement for external telemetry.

## Phase 7 — Incident response and DFIR

- [ ] Incident lifecycle, timeline, analyst notes, severity, containment/recovery playbooks, tasks, evidence integrity and export.
- [ ] At least three complete investigations in the authorized lab/synthetic workspace; link incidents to alerts, risks and remediation.
- [ ] Optional locally deployed Velociraptor with consent and least privilege; no remote-access service or Internet relay. Destructive response requires owner authorization.

**Exit gate:** three reproducible investigations with secure local evidence and audit trail.

## Phase 8 — Governance, risk and compliance

- [ ] NIST CSF 2.0 current/target profiles, CIS Controls v8.1 and NIST SP 800-53 mappings, control tests/evidence, policy lifecycle, vendor risk, reports and executive dashboard.
- [ ] At least 20 synthetic risks, 20 mapped controls, 10 pieces of legitimate control evidence and 10 policies; respect framework licensing.
- [ ] Trace risk → control → test → evidence → remediation; enforce access and audit.

**Exit gate:** complete auditable traceability, reports and framework profiles in a local installation.

## Phase 9 — IAM

- [ ] Local RBAC, organization isolation, separation of duties, access requests/reviews, privileged and account lifecycle governance; local MFA and recovery controls.
- [ ] Optional local AD/Samba directory integration on compatible hardware; no cloud identity requirement.
- [ ] Verify role boundaries and formal access-review report.

**Exit gate:** tested least privilege, unauthorized access rejected, auditable access review and local recovery.

## Phase 10 — Research and local machine learning

- [ ] Dataset registry with source, pinned versions, licensing, integrity, lineage, access and reproducibility; preserve original Smishing IMC25 priority pending licensing; continue approved PhreshPhish derived CPU sample.
- [ ] Import verified local datasets (including authorized original registry candidates); local training/evaluation, offline model artifacts, resource caps and sanitization.
- [ ] At least two reproducible research experiments; no external model inference or upload.

**Exit gate:** two repeatable experiments on approved local datasets with documented limitations and results.

## Phase 11 — DevSecOps and application security

- [ ] Local lint/type/unit/integration/E2E, SAST, DAST, dependency/container/secret scanning and SBOM; local findings import and tracked remediation.
- [ ] ASVS subset assessment, secure SDLC, release integrity, signed manifests/package verification, supply-chain controls.
- [ ] GitHub Actions may continue for disposable synthetic development tests and public vendor artifact verification only; never depend on them at runtime or send customer data/secrets.

**Exit gate:** verified local security pipeline, SBOM and ASVS assessment; required push and PR checks green for exact commit.

## Phase 12 — Offline release and operational readiness

- [ ] Repeat Phase 1 install/update/rollback/sign-in/recovery gates on all supported hardware/OS; local smoke/regression, performance, disk limits, retention and accessibility.
- [ ] Encrypted local export/backup where supported, documented restore drill, recover from corrupted/interrupted upgrade, verify uninstall preserves data by default.
- [ ] Test WAN-denied install and operation using complete offline bundles, including DNS/connection checks and network boundary review; no external identity, cloud storage, telemetry, remote secrets, feeds, update checks, fonts or runtime downloads.
- [ ] Publish versioned install artifacts, local install/admin guide, supported devices/routers, limitations and troubleshooting; optional downloadable completely synthetic offline Demo.
- [ ] Security review and final user acceptance; no public live/demo service.

**Exit gate:** a nontechnical user can install and securely run locally, monitor authorized devices and recover after failure entirely without Internet connectivity.

## Checkpoint discipline

After every implementation: relevant tests, deployment smoke, security/privacy regressions; after push verify exact-commit push **and** PR checks. Fix failures before reporting completion. Track evidence and blockers in PROJECT_STATUS.md; real-device tests stay local. Never merge an unaccepted live feature into main merely because CI passes. Report milestones rather than repetitive checklist dumps, and ask for user choices only where necessary.

## Original plan crosswalk

The [original roadmap](https://github.com/JaiyeofGod/AegisBridge/blob/90ed76fc3309b76c9defea91b46efe5304ebff11/ROADMAP.md) and [original master specification](https://github.com/JaiyeofGod/AegisBridge/blob/90ed76fc3309b76c9defea91b46efe5304ebff11/MASTER_REQUIREMENTS.md) are historical records.

| Original phase | New phase / disposition |
|---|---|
| 0–2 Requirements, bootstrap, authentication | 1, 9 |
| 3 Organization/assets | 2 |
| 4–5 Risk, framework/control | 8 |
| 6 Policy/IAM | 8, 9 |
| 7 Vulnerability intelligence | 5 |
| 8 Dataset registry | 10 |
| 9 Local hosting parity | 1, 12 (local only) |
| 10 Public hosting foundation | 1, 12 (replaced by local release) |
| 11–13 Range, endpoint, network telemetry | 2, 3, 4 |
| 14 Detection engineering | 6 |
| 15 Lab bridge | 3, 4 (local LAN only; no hosted bridge) |
| 16 Vulnerability management | 5 |
| 17 Incident response | 7 |
| 18 Research analytics | 10 |
| 19–20 DevSecOps, application security | 11 |
| 21 Recovery/resilience | 1, 3, 12 |
| 22 Public portfolio deployment | 12 (offline demo/package instead) |
| 23 Advanced DFIR | 7 |
| 24 Advanced identity/directory | 9 |

Retain the approved Figma design, sign-in/overview, reduced-motion/accessibility work and original non-goals: no second SIEM, malware execution platform, full scanner from scratch, IAM provider replacement, unlicensed framework republishing or offensive activity outside authorized lab.



## Phase 13 — Docker-free native distribution (additive extension)

Owner-approved extension to the 12-phase roadmap. Preserve existing Docker deployment and all prior acceptance gates. See [native distribution plan and evidence](../deployment/NATIVE_DISTRIBUTION.md) for the nine subphases and explicit completion gates. Native Live remains gated on equivalent security isolation and actual device acceptance.
