# AegisBridge Project Status

**Updated:** December 18, 2026. **Active work:** Phase 1 and Phase 2 integration. Main development preview includes merged PR #2 and PR #3.  
**Current planning authority:** [ROADMAP.md](ROADMAP.md) and [ADR-022](../decisions/ADR-022-local-only-distribution.md).


## Physical preview remediation candidate (2026-12-26)

- Mac Intel physical evidence on prior preview: Docker-free Demo/Live launch, administrator login and risk record creation verified by operator. Unexpected shutdown left stale PostgreSQL locks; operator recovered a separate copy and verified the risk record survived. Original installation retained. Artwork rotation works; translation deferred per operator.
- Candidate: boot-only PostgreSQL runtime-lock recovery, checkpointed Mac stop lane and nonzero guest failure status; private host recovery candidate export and key-authenticated Live reset. Password change requires current password, CSRF, operator account and session revocation.
- UI candidate: direct existing risk, incident and manual control assessment forms, operator-recorded indicators, theme application, scoped global local record search, overview security highlights, directory/business process views and enrollment preparation/clear.
- Opt-in host passive neighbor collection for Mac/Windows/Linux, local authenticated periodic import, optional MAC and cache-state storage, separate discovered-device inventory; no network scans, external DNS, automatic Wazuh enrollment or reliable disconnected inference. Hostnames, active authorized discovery, accurate reachability transitions and collector packaging/GUI authorization remain open.
- Fast local deployment suite: 219 tests (217 passed, 2 skipped); frontend dependencies unavailable in this workspace's offline package mirror, so TypeScript build, UI tests, Python 3.14 database integration, Swift compilation and physical acceptance remain pending. Source compilation checked on changed Python files. No production release or merge authorized.

- Exact-head CI on `6eadc35`: frontend 296 tests passed, API security 57 tests passed; Windows and macOS enrollment jobs passed on push and PR. Both end-to-end smoke runs failed at the outdated Add device text locator and implicit preparation assumption. Updated the browser smoke to exercise explicit preparation, approval revocation, and Clear, and reset preparation when approval changes. Full push/PR regression remains pending on the corrected commit; no physical acceptance or release inferred.

## Wazuh 4.14.12 patch alignment (2026-12-24)

- Candidate pins: Wazuh 4.14.12 manager, indexer, dashboard and endpoint packages; vendor Docker revision `08ed8401c0c2d15af5dbf9d165e0dfa0ff604878` and certificate generator 0.0.5. Existing 4.14.9 stacks remain identifiable for status/start/stop and same-revision recovery; no automatic upgrade or deletion. Existing old agents are not upgraded in place.
- Upstream 4.14.10–4.14.12 include authorization/permission, service recovery, vulnerability inventory and agent fixes. The 4.14.12 Docker template still has the old enrollment cipher string; explicitly exclude static RSA on new installations and cloned native upgrades. Custom cipher policies without that exclusion require review. Remote enrollment remains disabled in the managed Docker stack.
- Local deployment regression: 208 tests run, 206 passed and two platform/tool-dependent cases skipped. Hosted exact-head PR and push smoke are required.
- Validation boundary: fresh real-package native installation/upgrade, legacy-to-current Docker migration, signed offline vendor media, endpoint telemetry, and physical device acceptance remain unverified. Do not merge or publish production installers on the strength of synthetic tests alone.
- Vendor references: https://documentation.wazuh.com/current/release-notes/release-4-14-10.html, https://documentation.wazuh.com/current/release-notes/release-4-14-11.html, https://documentation.wazuh.com/current/release-notes/release-4-14-12.html.

## Verified baseline

- Local Kali VM: live app UI/API/storage/access passed; Wazuh alerts, recent agent snapshots and vulnerability index passed, after TLS/permissions fixes.
- Real Kali 001 and Windows 10 002 agents active; real Kali endpoint alert ingestion confirmed by local SQL existence check. Windows shown active in Asset Inventory. These are earlier lab observations, not a fresh acceptance run of the latest commit.
- Last implementation baseline `90ed76fc3309b76c9defea91b46efe5304ebff11`: 42 fast deployment tests passed; hosted push and PR each passed Linux deployment smoke, Windows and macOS checks (six jobs). Fixtures only. Vulnerability pagination fixture 1,251 records, monitoring history/freshness, cached restart and SOC normalization covered. Native endpoint scripts exist; fresh native end-to-end installation on physical Windows/macOS not yet verified.
- PR #2 merged to main at `97fe155` at owner direction as a development preview. Both exact-head push/PR smoke and post-merge push smoke plus packaging passed. Fresh native Windows/macOS and WAN-disconnected physical acceptance remain unverified; no production certification.

## Sign-in artwork acceptance (December 18)

- October baseline `361ad1cf` finalized the local Spline integration; later `e5982d64` preserved the canvas after noncritical adjustment errors. Historical readiness/canvas checks alone did not demonstrate rotation.
- Latest user-supplied Both (Auto) export is preserved unchanged. The pinned runtime 2.0.258 is used directly, with local decoders, a bounded load lifecycle, and a centered orbit pivot. Any unsupported/failed renderer falls back to 24 locally rendered, drag/keyboard-selectable views of the same model (not live 3D). Reduced motion retains the still.
- The orbit sprite is 6 columns × 4 rows, 600×400 per frame, 15° horizontal increments, derived from the local export SHA-256 `a19f6b0a61d58843237b9b34130ca32b4b09844e86ba91138128a999a8fcc08b` using the pinned runtime; pivot `(0,150,0)`, authored elevation, fit zoom. No third-party artwork or external runtime request. Sprite SHA-256 `ee23d2088e32f07622e1b781766e17cabf34cb33c12cfc048f8d34cea4ee589c`.
- Earlier isolated browser WebGL/WebGPU rotation, no-GPU drag, rejected download, 7 sign-in component tests, and 87 fast deployment tests passed. Owner subsequently confirmed sign-in artwork and rotation on a fresh source-based Live installation on a physical Lenovo Windows PC (exact checked-out SHA not recorded); this is not native installer or Kali acceptance.
- Both full hosted smoke runs at `dd7ed57` failed when the no-GPU fallback slider was hidden from the accessibility tree by the artwork card's `aria-hidden` attribute. The correction removes that ancestor attribute (the decorative still remains hidden) and adds a full sign-in page regression. Original scene, sprite, runtime and camera unchanged. Corrected-head push/PR smoke and local Kali offline acceptance remain pending; no merge until verified.

## Merge candidate reconciliation (December 18)

- PR #1 (legacy optional self-hosted/cloud path) is superseded by the local-only Live/Demo architecture. Carry forward Live startup validation, login throttling, hidden API documentation and local browser security headers; do not carry forward the competing deployment mode or obsolete cloud guidance. Corrected-head CI and real-device acceptance are still required before merging; earlier 7591a06 push/PR smoke and both packaging workflows passed.

## Phase 1 release assembly increment

- Local lab evidence for `7149f65`: existing Kali and Windows agents reconnected; actual failed-sudo alert appeared in SOC; monitoring history transitioned to active; vulnerability scan completed after batches 1000/1000/1000/188; cached offline app restart retained alerts, assets and findings. Full host reboot required explicit managed Wazuh start, then integration probes passed. Windows final reboot was owner-reported. Full WAN-disconnected lab and fresh native installs remain open.
- Added a versioned offline release catalog and allowlisted assembly/verification path for Windows amd64, macOS amd64/arm64 and Debian/Ubuntu amd64. Binds child manifests and native installer SHA-512; Linux requires pinned Wazuh media. No vendor payloads are distributed automatically.
- Setup wizard accepts one trusted release digest and selects components without terminal commands; preflight checks local engine, Compose, architecture, minimum CPU/RAM and staging capacity before image import. Docker VM disk capacity remains separate.
- Same-configuration cold application image update and rollback preview: original volumes remain read-only during generation copy; old image aliases and durable recovery journal allow rollback without deleting either generation. Shared runtime image/config changes refuse; full config/dependency migration, combined Wazuh backup/restore, complete vendor/offline dependencies, production signing and physical-device acceptance remain outstanding. Local state-machine tests and disposable CI smoke exercise upgrade/rollback; no phase closure claimed.

## Phase 1 guided release setup increment

- Windows PowerShell bootstrap accepts an independently trusted local release digest, stages and verifies the exact native installer, and passes the release selection to the native GUI. No network request, silent elevation, execution-policy bypass or automatic license acceptance. The GUI offers verified bundled runtime media if the local engine executable is missing; existing runtime installations are not replaced. Any existing source-based workspace remains protected by the setup engine.
- Cross-platform GUI accepts explicit release path and digest. Local tests: 103 cases, 102 passed and one Windows-specific case skipped on Linux; GUI self-test passed. Windows packaging CI exercises bootstrap verification with disposable bytes; final hosted results and physical acceptance are separate.
- This is a local-media preview, not a published package-manager command. Vendor redistribution authorization, complete OS/virtualization prerequisites, signed distribution and real native installation are not verified. Docker Desktop is still the supported Windows/macOS vendor runtime in this preview. No cloud hosting, runtime telemetry integration, or real user data added.

## Phase 2 inventory increment (owner requested parallel progress)

- Inventory enumeration uses bounded composite continuations for recent monitoring snapshots and authorized offset pages for the legacy manager API. Fixed time window, maximum 10,000 visible records, 250 records per request, 128-page and 120-second budgets. Truncation, malformed/incomplete results, conflicting identities and denied access do not commit a partial inventory or infer device deletion.
- Local asset bindings record the observed manager agent ID in a nullable, organization-scoped unique field. Existing assets bind on their first successful observation; no backfill inference. Automatic name/ID reassignment is refused. A manager replacement or intentional re-enrollment needs an explicit lifecycle policy; the numeric ID is not a cryptographic device identity.
- The Asset Inventory UI now requests server pages, resets pagination on filter/section changes, and labels the first-page summary as partial when applicable. Browser smoke navigates 13 synthetic pages and tests filter reset.
- New pure pagination regression cases exercise 1,251 synthetic records, exact limits, sparse continuations, stale data, duplicate and conflicting identities. Disposable API smoke exercises 1,251 persisted rows, reimport, unknown status, identity collision rollback and denied indexer access. Existing local freshness and RBAC are preserved; physical enrollment and native agent media are not verified.
- Phase 1 increment merged at owner direction as a development preview; physical and remaining implementation gates remain open. Phase 2 remaining: native offline endpoint packages and explicit pairing, readiness/retry, revocation/re-enrollment/lost-device policy and real authorized Windows/Linux/macOS onboarding. Exact-head CI required before merge.

## Phase 1 work (new priority)

Finish Phase 1 before resuming Phase 2/3. An application-image transfer preview now exports only explicit local application/dependency tags and checks separately trusted manifest SHA-512, archive checksum, platform, Compose configuration and exact identities before/after loading. Offline startup rejects remote Docker contexts, enabled public feeds and unmanaged Wazuh. Fast local tests passed (55), including effective Compose settings and desktop launcher checks; exact-commit hosted checks and real offline installation acceptance tracked separately. The native desktop preview now selects local Live/Demo, rejects external navigation and removes hosted-origin configuration. Windows preview is configured to embed offline WebView2; verify native install on real Windows before acceptance. Demo and Live backend network and effective offline Compose settings are checked before offline launch. The desktop launcher remains separate from the graphical setup preview. The setup wizard checks a local Docker engine and a trusted application-image manifest, uses private installation state, creates the first Live account and recovery file, and verifies local services without image pulls. The setup preview additionally invokes verified local Docker runtime packages, supports graphical account recovery and service lifecycle, and implements cold application backup/restore. A Linux Wazuh media preview removes target Git and network-dependent certificate tooling, with online feed refresh disabled. The graphical Linux Wazuh connection is implemented; unsigned native setup packaging now targets Windows EXE, macOS DMG (Intel and Apple silicon) and Linux DEB. Complete offline vendor prerequisites, Wazuh backup/restore, upgrade/rollback, production signing and physical-device acceptance remain open. Automated and lab evidence must be tracked separately.

## Immediate checkpoints

1. **Phase 1 first:** finish native local app wizard, offline runtime/Wazuh bundles, local lifecycle/backup/recovery and real cross-platform acceptance.\n2. Phase 2: agent inventory pagination, readiness/retry, revocation and actual fresh native endpoint onboarding/authorization.
3. Phase 3: alert backlog pagination and recovery; full latest-commit local multi-endpoint acceptance, alerts, vulnerability refresh, restart and failure handling. Verify checks before merge.
4. Phase 1 remaining (detail): native application installer/wizard and complete offline bundles, local upgrade/rollback/uninstall. Existing initial downloads and optional external feed paths are legacy gaps, not compliant with final offline policy.
5. Phase 4 onward: home Wi-Fi/network discovery and supported sensor/router monitoring, offline intelligence, SOC/DFIR, GRC/IAM, research, DevSecOps and local production readiness as gated in ROADMAP.

No cloud/public service or outbound customer telemetry is permitted; public hosting and outbound hosted bridge are superseded. Hosted Actions are development testing only. Do not mark phases complete based on implementation or synthetic CI alone.

## Historical Phase 0 status (original numbering)

The below is retained for architectural provenance only, not current work sequencing.

**Last updated:** October 24, 2026  
**Current phase:** Phase 2 — auth + domain GET RBAC + CSRF-protected writes, including evidence objects and policy lifecycle/versioning/acknowledgement  
**Next:** Remaining mutations (integrations, reports). MFA, SSO, password reset, rate limiting, and Cyber Range remote control remain out of scope. Documented catalog relationship create, update, and delete are implemented.

---

## 1. Snapshot

| Item | Status |
|---|---|
| Master requirements | Present (`MASTER_REQUIREMENTS.md` v2.0) |
| Design handoff | Present (`DESIGN_HANDOFF.md` v1.0) |
| Phase 1 plan | Present (`PHASE_1_IMPLEMENTATION_PLAN.md` v1.1) — corrected routes/tooling |
| Minimal Phase 0 docs | Complete |
| Application code | API domain schema + web UI on local mocks |
| Domain schema | Through `20261024_0020` (experiment result fields on `dataset_experiments`) |
| Read API | `/api/v1` through reports, datasets, experiments, cyber-range, governance (controls catalog: page/`q`/framework/implementation_status/sort; control detail includes mapped risks), policies (catalog: page/`q`/status/sort + mapped controls), risks (detail includes mapped controls), incidents (detail task summaries + `/incidents/{id}/tasks`), operational directory (`GET /directory/users`, `directory.read`, active same-organization users only), evidence detail + private object download, vulnerability detail `intelligence` provenance (NVD timestamps, KEV catalog metadata, selected EPSS fetch time; list payload unchanged) |
| Authentication | Sessions + CSRF synchronizer tokens; domain GET RBAC enforced |
| Write API | Preferences, risk treatment, risk↔control link/unlink, incident update, incident response tasks (`TASK-NNNN`; completion does not close the incident), vulnerability remediation, vulnerability intelligence refresh (`POST /vulnerabilities/{id}/intelligence/refresh`; external CVSS/EPSS/KEV only; does not change remediation or `action_decision`), administration, governance, evidence objects, policy lifecycle, policy↔control link/unlink, and documented Cyber Range catalog relationship create/update/delete (`cyber_range.manage` + CSRF; one relationship at a time; catalog metadata only); integration and report writes and Cyber Range remote control remain deferred |
| Local admin credential | `AEGIS_DEV_ADMIN_PASSWORD` is the only development password source. Seed rewrites the `USR-0001` Argon2id hash in local/dev; production skips it. Pytest does not touch that row |
| Backend tests | Dedicated PostgreSQL database via `TEST_DATABASE_URL` (default `aegis_test`). Alembic `upgrade head` once per session. Same database as `DATABASE_URL` is refused. The previous Administrator hash snapshot/restore workaround is removed |
| Frontend API connection | Reads + CSRF client + preferences, risk treatment, risk↔control mapping UI (paginated control selector; relationship-only, no score/effectiveness changes), incident update, incident response tasks (`TASK-NNNN` on the incident Tasks section; completion does not close the incident; cancellation preserves history; no delete; assignee picker uses `GET /directory/users` when `incident.manage` and `directory.read` are both present), vulnerability (detail shows NVD, CISA KEV, and FIRST EPSS separately, including persisted provenance and KEV catalog metadata from `intelligence`; CISA due date stays separate from remediation due date; `vulnerability.manage` can refresh one CVE and does not change remediation or `action_decision`), administration, governance/evidence objects + Policy Management UI (lifecycle + policy↔control mapping + server-side control/policy catalog search/pagination); Threat Intelligence indicators show source, data origin (external feed or simulated), and selected-row provenance for ThreatFox and URLhaus. Malicious URL values stay plain text. Source confidence stays separate from the AegisBridge confidence label. The list is server-paged at 25 rows. There is no blocking and no compromise inference. The MITRE ATT&CK tab (`threat_intel.read`) browses the pinned Enterprise 20.0 catalog with server-side search, tactic filter, and pagination; Cyber Range catalog relationship create/update/delete is available with `cyber_range.manage` (Administrator and Security Engineer; SOC Analyst, CISO, and Read Only stay read-only; GRC Analyst and Auditor have no Cyber Range access). Integration and report writes and Cyber Range remote control stay disabled |
| Object storage | S3-compatible abstraction; SeaweedFS locally; Cloudflare R2 for hosted; optional health check |
| Package installs | API via uv; web via pnpm (`apps/web`) |
| Cyber range | Not deployed. Lenovo runbook is `docs/lab/LENOVO_WAZUH_SETUP.md` (official single-node Wazuh 4.14.9, loopback only, one host agent). The Mac session cannot reach the Lenovo, so nothing was installed |
| Background sync | Celery worker and Beat on the host. Valkey is the broker. Daily 06:00 UTC refresh of tracked CVEs: NVD per CVE, CISA KEV once, FIRST EPSS in batches of 100. ThreatFox and URLhaus recent indicators run at 00:15, 06:15, 12:15, and 18:15 UTC, at most 500 records per source. Wazuh indexer alerts poll every 5 minutes on the `integrations` queue when `WAZUH_ENABLED=true`, with a 15-minute lookback and a 500-row cap. Disabled Wazuh polling makes no indexer call. Run status is stored in PostgreSQL. Manual vulnerability refresh remains. Remediation and `action_decision` are unchanged. ATT&CK Enterprise 20.0 is a manual STIX import, not a Beat job |
| ATT&CK catalog | Pinned Enterprise STIX 2.1 release 20.0. Tactics, techniques, and sub-techniques. Read APIs under `/api/v1/attack` use `threat_intel.read`. The Threat Intelligence page shows that catalog when the session has `threat_intel.read`. Detection string ids stay on `attack_techniques` |
| Research datasets | Manual ingest for approved catalog ids. PhreshPhish (`DS-0006`, `phreshphish/phreshphish`) is the first source. The full artifact is about 36.6 GB and is refused by the 512 MiB cap, so no full copy is stored. Profile `phreshphish-url-baseline-v1` derives a private `url`/`label` sample (1,000 train, 200 balanced test) from pinned revision `eca603e0ecd4f698f8d4d226c088659e72681239`, fingerprint `de5b492458c1173d4f267ec8c8ea301d224ba4dd4fd03a41859c66d8819a75f2`. The catalog status stays `not_downloaded`. Profile `phreshphish-url-ffn-v1` trains a CPU URL 4-gram FFN on that ready version only. One completed run is `RSCH-0005`: accuracy 0.825, phishing caught 75/100, benign false positives 10/100. Reports → Research reads that result: provenance, corrected feature pipeline, NumPy CPU model settings, metrics, confusion matrix, and SHA-256 integrity hashes. The historical comparison is descriptive. There is no training control, model download, raw URL preview, training HTTP route, or dataset/experiment Beat schedule |
| Hosting | Not deployed. The launch runbook is `docs/deployment/FIRST_PRODUCTION_LAUNCH.md`. Runtime pins, the Render blueprint, and `python -m app.production_check --deployment` are in the repo. No production account, secret, or migration has been applied |

---

## 2. Phase 0 Minimal Gate Checklist

| Artifact | Status |
|---|---|
| `ARCHITECTURE.md` | Created |
| `DATA_ARCHITECTURE.md` | Created |
| `SECURITY_REQUIREMENTS.md` | Created |
| `THREAT_MODEL.md` | Created |
| `HOSTING_AND_DEPLOYMENT.md` | Created |
| `ROADMAP.md` | Created |
| `PROJECT_STATUS.md` | Created |
| `VERSIONS.md` | Created |
| `docs/decisions/` initial ADRs | Created |
| Project risk register | Created (`PROJECT_RISK_REGISTER.md`) |
| `PHASE_1_IMPLEMENTATION_PLAN.md` corrections | Applied |

### Deferred beyond minimal gate (optional follow-ups)

| Artifact | Notes |
|---|---|
| `FRAMEWORK_STRATEGY.md` | Can expand from master Parts II before Phase 5 |
| `LAB_ARCHITECTURE.md` | Before Phase 11 |
| `DATASET_CATALOG.md` | Before Phase 8 |
| `API_INTEGRATION_MATRIX.md` | Before Phase 7 (Appendix A exists in master) |
| `CONTRIBUTING.md` / `SECURITY.md` / `CHANGELOG.md` | With Phase 1 bootstrap |

---

## 3. Approved Decisions (Phase 0)

- Complete Phase 0 before Phase 1 (**Option A**)
- Tooling: **pnpm**, **uv**, **Pyright**, **Prettier**
- Early dev: Compose for Postgres/Redis/Valkey/SeaweedFS; **host-run** React + FastAPI
- Celery: Phase 0 started from a minimal foundation. Current code schedules the daily vulnerability-intelligence job and a 6-hour ThreatFox/URLhaus IOC job. UI schedules, autoscaling, and a production managed queue remain future work
- Routes: `/signin`, `/account/workspace`
- Post-bootstrap UI: real Figma Sign-in + Overview
- Figma access available

---

## 4. Blockers for Phase 1

**Minimal Phase 0 gate:** complete. Phase 1 may start after explicit approval.

Still verify at Phase 1 start:

- Docker available on Mac
- Node 24 LTS and Python 3.14.x installable
- Package version availability for React 19.3 / Vite 8 on Apple Silicon

---

## 5. What Not To Do Until Phase 1 Is Approved

- Do not scaffold React or FastAPI until Phase 1 authorization
- Do not install application packages during Phase 0
- Do not download datasets, install Wazuh, or fabricate evidence



## Offline endpoint media and readiness follow-up

- Native endpoint helper preview builds use PyInstaller on Linux/macOS and native PowerShell on Windows. Offline kit assembly verifies independently trusted helper and pinned package digests, binds target and exact filenames, and rejects extra files. Keys remain separate; native installer signatures and private-route guards still apply.
- Read-only exact name/ID connection readiness polls are bounded and return nonzero on timeout; no automatic re-registration, remote command, revocation or deletion. Tested with disposable fixtures; real fresh device onboarding, production signing and complete runtime/OS dependencies remain open.


## Phase 1–3 recovery and lifecycle development preview

- Managed Wazuh cold same-version backup/restore: local configuration, named volumes and revocation ledger; digest verification, fresh target only, cached images, no upload. Separate from application backup; production migration and physical recovery acceptance remain open.
- Managed endpoint revocation and replacement: exact name/ID, explicit approval, pending/revoked local journal, distinct replacement identity; historical records preserved. Native physical revocation/re-enrollment, app-level retired-device presentation and signed release publication remain open.
- Local Live alert synchronization: bounded oldest-first windows, durable search-after and atomic checkpoint/record commit, outage catch-up with overlap, duplicate suppression and analyst-state preservation. Existing nonlocal behavior retained. Index retention and delayed events outside the overlap are not guaranteed to be recoverable. Physical lab restart and outage acceptance remains open.
- Automated smoke coverage includes disposable Wazuh manager revocation and cold restore plus synthetic HTTP against disposable PostgreSQL for alert backlog and interrupted transactions. No owner data is used. Completion of these acceptance tests is not a production sign-off.



### Phase 4–6 local security review increment

- Passive private-subnet neighbor and Suricata metadata intake with explicit approval,
  deduplication, minimized fields, discovered-only identity and 30-day retention.
- Offline digest/date-verified NVD, KEV, EPSS, OSV and pinned ATT&CK imports; public
  vulnerability/threat feed jobs and individual CVE lookups blocked in Live.
- Experimental versioned 12-rule metadata review pack, 36 synthetic fixtures,
  administrator-approved alert triage and SSVC decisions. Not a deployed Sigma engine.
- Deployment smoke exercises authenticated API and database paths with disposable data.
- Still open: native sensor/router provisioning, full network and DNS anomaly workflow,
  physical range isolation acceptance, signed feed distribution, real endpoint findings
  enrichment, full OSV package applicability, full Sigma/Sysmon rule deployment,
  correlation/suppression and investigation ownership/handoff, physical benign scenario
  acceptance, and dedicated UI for these new workflows. Do not mark phases complete
  solely from synthetic fixtures.

### Phase 7–10 local workflow development preview

- Local case API creates manual investigation tasks, timeline notes and alert/risk/vulnerability links. Evidence bytes are verified before linking and manifest export. Closure requires finished tasks and linked evidence; no remote endpoint response is executed.
- Local risk and control references, current/target profile, operator-declared cross-framework relationships and exact test/evidence traceability extend existing governance and policy APIs. Synthetic smoke coverage is not an official framework mapping or audit certification.
- Local console user provisioning, independent access requests and review snapshots, audit export and session revocation support account lifecycle. Approval is not a grant; an authorized administrator must separately change roles.
- The offline numeric CSV classifier compares a majority baseline and nearest centroid on explicit train/test splits with a supplied SHA-256, resource bounds and deterministic manifests. No external inference or raw-row storage; license authorization is operator-declared.
- Still open: dedicated UI for these endpoints, full vendor risk and formal framework content, full grant/approval lifecycle, MFA, comprehensive legacy-route isolation audit, directory and optional Velociraptor integration, legal approval and real dataset experiments, physical acceptance. Synthetic CI fixtures do not complete entire phases.

### Phase 11–12 local assurance and release hardening preview

- Deterministic CycloneDX lockfile inventory; bounded, redacted tracked-source
  secret patterns and selected AST review. Digest-bound Trivy JSON findings
  import with manual disposition continuity; missing scanner output is not run.
- New source/installer assurance, frontend checks and targeted security-contract
  CI jobs; limited disposable loopback DAST, backend network/port and local DNS
  assertions, and same-origin browser navigation checks.
- Optional independently pinned Ed25519 signed-release verification checks the
  entire prepared media tree; authenticated CMS encrypted cold-backup envelope
  for local application or managed Wazuh backup directories, preserving originals.
- Local operations and ASVS-aligned subset assessment guide added. Remaining:
  full scanner/database distribution and actual scan evidence, full ASVS/type
  coverage, image-layer SBOM, native publisher signing/notarization, wizard trust
  enforcement, full offline OS/runtime media, broader upgrade migrations,
  complete physical WAN-denied acceptance and production release publication.
  No production certification or supported-OS claim from synthetic tests.

### Continuous metadata follow-up

- Foreground Linux EVE and dnsmasq collector uses only the loopback session API, owner-only checkpoints, minimized metadata, bounded batches, partial-line/retry handling and explicit stop on rotation or outage. No persistent daemon or native router administration.
- Authorized selected-metadata Sigma export via UI/API, exact event bytes and SHA-256; actual pySigma synthetic smoke added to CI. Not continuous rule execution or raw log coverage. 
- Verified NIST OSCAL revision 5 catalog reference conversion with digest-bound batches; actual licensed/source catalog acquisition and import remain operator tasks.
- See docs/deployment/CONTINUOUS_METADATA.md. MFA and existing sign-in artwork unchanged. Physical sensor, production dependencies/signing and independent full coverage acceptance remain open.


## Phase 13 — native distribution development preview

- Added a Docker-independent Linux Demo process supervisor, isolated native rootfs build/smoke workflow, target-bound split media verification, Windows WSL2 import preview and macOS virtualization capability probe. Existing Docker Compose and Live constraints are unchanged.
- Local native contract suite: 15 tests passed (synthetic files/processes). Full existing local tests in a partial source snapshot cannot verify omitted Spline assets. Hosted exact-head native smoke, packaging, security and existing deployment workflows remain pending when this entry is authored; do not infer success.
- No native Live release, Wazuh guest provisioning, platform installers, GUI integration, production signing or physical acceptance yet. See [Phase 13 native distribution](../deployment/NATIVE_DISTRIBUTION.md).

- Initial hosted push/PR native smoke at `27ff0d1` built the real rootfs, initialized PostgreSQL, applied all migrations, seeded and authenticated the Demo account, and passed UI/API/storage/access checks in the WAN-disconnected namespace. It failed during stop/restart. Added a listener-vs-TIME_WAIT regression and restart diagnostics; 16 local native contract tests passed. Exact corrected-head hosted tests remain pending.

- Main `455f1ab` hosted native preview, security, and post-deployment smoke workflows completed successfully. The native Demo restart gate is now verified in hosted CI.
- Second increment adds a loopback-only native Live preview, separate private state/account setup and scheduler, pinned Wazuh HTTPS reader integration, synthetic alert ingestion smoke, and Windows amd64 WSL import media preparation. 19 local native contract tests passed. Exact-head push/PR workflows and all real-device gates remain pending; no actual native Wazuh server, host installer or production signing is claimed.

- Follow-up adds the native recovery console and integration checks for single-use recovery keys, password rotation and session revocation. Full local deployment regression snapshot: 175 tests run (174 pass, 1 skip); original artwork bytes restored to the test snapshot and verified against pinned SHA-256. Native smoke at the first preview commit passed on the PR. The recovery revision requires new exact-head CI evidence.

- Exact-head `50058ab` completed all 28 hosted jobs successfully. Third native preview increment adds cold application backup/restore/candidate staging, Wazuh offline vendor media verification and guarded installer, Windows Demo launcher, Linux import, bootable amd64 VM recipe and macOS VZ launcher, and an exact-run draft-release pipeline. Local contract tests passed (24). Real native Wazuh installation, Windows/macOS guest boot and UI, production signing/distribution, actual upgrade cutover and physical acceptance remain unverified; exact-head hosted checks pending.

- `c9c5ddb` native workflows both passed, including real stopped-state backup/restore/candidate boot and offline QEMU amd64 appliance boot to Demo readiness. Added unified standalone host installer/launcher packaging for Windows, Linux, Intel Mac and Apple Silicon Mac, with explicit safety preconditions. Local full deployment snapshot: 180 passed, one skipped. New exact-head workflows pending; host install/launch, real Wazuh integration, ARM64 runtime media, macOS browser access and production acceptance remain open.

- Added fixed localhost-only Virtio socket browser bridge for the macOS VM. Guest proxy forwards only Demo HTTP port, rejects non-host CID and limits concurrent connections; host bridge uses a fixed loopback listener and no virtual NIC. Bidirectional relay test passes locally. Hosted compilation and appliance regression pending, and the physical Mac browser transport must still be tested.

- `3a52c8d` completed 32/32 push and PR checks. Next increment adds ARM64 runtime/VM build and boot matrix, six-target draft catalog, offline Debian dependency validation/install, guarded Microsoft WSL prerequisites, Linux isolated Live setup entrypoint, least-privilege indexer reader provisioning and same-version Wazuh cold backup/restoration with retained originals. Local deployment regression snapshot: 186 passed, one skipped. Exact-head hosted verification pending. Real vendor dependency closure, live endpoint LAN path, Windows/macOS Live launch, real-package restore, integrated production installers and signing/publication remain open; no physical acceptance inferred.


### Phase 13 native integration candidate (2026-12-24)

Implemented dedicated Linux agent-only LAN relay, isolated Windows/macOS Live launch paths, offline signed-index dependency collection, guarded forward Wazuh patch-upgrade, integrated per-platform media and owner-signed production publication gate. Local deployment regression: 194 tests, 193 passed, one skipped. Hosted exact-head checks and real-device acceptance remain required. Native Windows/macOS Wazuh telemetry handoff, actual vendor media closure/migration and publisher signing are not yet certified. Existing Docker runtime and Spline assets unchanged.


### Phase 13 publication and acceptance follow-up

- Exact head `16b0513`: all 44 push/PR jobs passed; local regression 200 run, 199 passed, one skipped. Added isolated native desktop Wazuh reader, independent vendor acquisition/dependency tooling, cloned-VM real-package acceptance and signed production assembly. Synthetic fixtures are not real endpoint acceptance.
- New increment adds integrated signed/stapled macOS DMG assembly and independent publication verification, guarded architecture-specific public vendor acquisition workflow, and read-only desktop acceptance of fresh linked Wazuh alerts, active agent and successful alert/agent/findings polls. Real-package acceptance now demands exact target central package versions. Local deployment regression: 205 tests run, 203 passed, two platform/environment skips. Exact new-head hosted verification pending at authoring. No production artifacts have been signed or published; no real vendor pins, media, physical telemetry, or cross-version vendor migration supplied or accepted. Existing Docker runtime and Spline unchanged.

### Intel Mac physical preview feedback (2026-12-26)

- Operator verified the SHA-256 downloads and native catalog, Intel architecture,
  separate Docker-free installation and actual VM Demo boot on macOS 15.8.3.
  Native UI/API/storage/access checks passed and the browser login page opened.
  Artwork loaded and animated smoothly; full interactive rotation was deferred.
  Demo authentication was blocked by missing host access to the generated
  password (not by a failed authentication attempt).
- Added a Mac-only, explicit local-terminal Demo credential display over a
  separate one-shot virtio channel; neither Live nor the original Docker
  deployment changes. New matching host/VM preview media are required; install
  into a new test directory to preserve the previous disk. Five new local
  regressions passed; full local deployment suite: 213 run, 211 passed,
  two skipped. Hosted exact-head compilation, workflows, physical login and
  repeated credential retrieval remain pending. No production signing or
  publication is implied.
