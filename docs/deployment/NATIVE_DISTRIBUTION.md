# Phase 13 — Docker-free native distribution (development preview)

Phase 13 adds a distribution path, not a replacement for Docker Compose or
the shared React/FastAPI application. Native development must preserve ADR-022,
the existing Demo/Live separation, the original sign-in scene, local account
recovery, and owner-only network monitoring. MFA stays out of scope.

## Implemented first increment

- A Linux native foreground **Demo** supervisor for a prepared, disconnected,
  dedicated test guest. PostgreSQL, Valkey, SeaweedFS, FastAPI, Celery worker
  and nginx are real local processes. No Docker daemon is involved at runtime.
  The existing local verification routine is reused. Separate private state,
  generated credentials, explicit loopback binding and disabled public feeds;
  no existing Docker workspace is reused, deleted or migrated.
- A build-time rootfs assembly recipe reuses public build dependencies and
  the locked application. GitHub CI builds it with Docker, exports the
  filesystem, then tests it via a Linux chroot in separate PID, IPC, mount and
  networking namespaces without a default route. This tests native execution,
  not a physical installer. It exercises a synthetic account and cached restart.
- Native media split/stage commands enforce an independently trusted SHA-512
  catalog, exact target, revision, ordered parts, per-part sizes/hashes and
  final artifact identity. Nothing is extracted or executed automatically.
  A matching digest is not a production signature or dependency license review.
- Windows WSL2 preview import accepts only verified, target-specific tar media
  into a separate named distribution and new location. It does not start,
  unregister or reconfigure existing distributions, install WSL, or create a
  native desktop installation. Windows-target rootfs preparation is added in the second increment.
- macOS Virtualization capability probe: compile/run on hosted macOS; does not
  boot a guest, forward ports or provision a backend.
- Dedicated CI contract matrix for Linux, Windows and macOS and Linux native
  Demo smoke. The artifact is development-only and uploaded only on opt-in
  workflow dispatch or a successful main workflow.

## Development commands

Use a disposable checkout/guest; do not run the preview against existing
installed accounts or real monitoring data. Build tools may require internet
access on the development machine. The target must be isolated from WAN by
the operator; the runner itself does not configure a firewall or assert that
this condition is independently proven. CI has separate network isolation.

```sh
python3 -m unittest discover -s tests -p 'test_deployment_native_phase13.py' -v
```

For a verified, operator-prepared Linux test guest with native dependencies,
build the Demo frontend with the existing offline font policy and supply
absolute executable paths. Example paths for the CI rootfs:

```sh
python3 -m deploy.native.demo \
  --state /home/aegis-native/state \
  --python /opt/aegisbridge/apps/api/.venv/bin/python \
  --postgres-bin /usr/lib/postgresql/18/bin \
  --valkey /usr/local/bin/valkey-server \
  --weed /usr/local/bin/weed \
  --nginx /usr/sbin/nginx --mime /etc/nginx/mime.types \
  --dist /opt/aegisbridge-web --isolated-test-guest
```

Always use a dedicated unprivileged OS account and dedicated private directory.
Demo credentials are held in that state directory, not passed on the command
line. Ctrl-C stops the supervised processes. Never open the service ports to
the LAN. Do not use a source checkout with a local .env file.

## Completion gates

| Subphase | First increment | Remaining |
|---|---|---|
| 13.1 Architecture | Additive native module; unchanged Docker path | Final supported OS/resource matrix, native Live isolation contract |
| 13.2 Runtime | Native Linux Demo process supervisor and build recipe | Real smoke evidence, installed service supervision, Live lifecycle, production upgrades |
| 13.3 Linux | Linux amd64 development rootfs CI | Physical installation, DEB/RPM integration, ARM64, supported distro validation |
| 13.4 Windows | Verified WSL import preview | Build Windows media, WSL prerequisites/guest start, host forwarding, installer lifecycle, real Windows acceptance |
| 13.5 macOS | Host capability probe | Architecture-specific guest, signed VM helper, networking, DMG integration and physical acceptance |
| 13.6 GUI | Existing wizard preserved | Verified native media selection and orchestration in wizard and desktop |
| 13.7 Security | Explicit Demo-only boundary, digest-bound media, local service config | Native Live security review, Wazuh, authorized sensors, signed trust anchor, full offline prerequisites, native backup/recovery |
| 13.8 Release | CI artifact preparation | Native release matrix, signed manifests, production publisher credentials, licenses, SBOM and remediation, publication |
| 13.9 Acceptance | Contract tests and native Linux smoke workflow | All hosted checks, real device offline installation, monitoring, reboot, recovery, artwork and feature parity |

## Second increment: isolated Live preview (not an installed product)

The same runner now accepts `--mode live`. The state and built frontend must
be separate from Demo; use `--dist /opt/aegisbridge-web-live`. The Live preview
rejects all network interfaces except loopback and requires the private service
hostnames to resolve exclusively to 127.0.0.1. It does not edit host networking.
Use only a disposable isolated guest. It retains the existing API's Live
configuration checks and starts the real scheduler. No development user is seeded.

First launch requires `--account-file` pointing to an owner-only (0600) JSON file
with email, name, organization and password strings. Credentials are sent to the
existing local console through stdin. The account file is not removed; secure it
after use. A fresh recovery candidate is written privately and durably before
account creation; treat it as active only after the success message. Omit the
account file for subsequent launches. For recovery while the isolated Live database is running, use
`python3 -m deploy.native.recovery --state /home/aegis-native/live-state --python
/opt/aegisbridge/apps/api/.venv/bin/python --credential-file /path/to/private.json`
with an owner-only JSON file containing email, password (new), and key (old).
The existing account console revokes sessions and consumes the old recovery key.
Candidate recovery files from failed attempts are not active; keep only the
confirmed active key in secure offline storage. This is not a recovery UI.

Optional `--wazuh-reader` accepts a separate owner-only JSON file containing
username, password and ca_sha256 strings. Provision a dedicated read-only
indexer identity and trusted CA at /run/aegis-ca/wazuh.pem in advance. The CA
must be root-owned and non-writable by group/others. A pin and verified HTTPS
handshake are mandatory. The indexer must be on the same loopback-only guest
as wazuh.indexer:9200. The native runner does not provision Wazuh itself or
admit real endpoint traffic.

CI exercises the real worker and database using a synthetic HTTPS indexer,
not Wazuh manager/indexer/dashboard or real endpoint logs. It checks account
creation, authenticated routes, restart, and alert persistence. Windows amd64
WSL import media is prepared from the identical tested Linux filesystem and
independently verified; this is not proof of WSL boot or host connectivity.

Remaining gates: actual Wazuh managed native provisioning and secure endpoint
LAN path; bootable macOS guest; installed service/upgrade/backup lifecycle;
graphical installers; cross-architecture and full offline OS prerequisites;
production signing, SBOM and release publication; physical acceptance.
The existing Docker Demo/Live path stays unchanged. Do not distribute or
merge this Live preview as a production-ready release.

## Third increment: offline lifecycle and platform media

These are still development-only components. The original installed Docker
path is unchanged. Do not treat the isolated native guest as an accepted Live
product.

- Linux cold-state backup: while the native supervisor is stopped, run
  `python3 -m deploy.native.lifecycle backup /absolute/state /absolute/backup --mode demo`.
  Record the SHA-512 independently; the backup includes local secrets, so keep it
  on encrypted owner-controlled media, never GitHub. Restore with the same mode
  and independent digest into a new directory. `stage-upgrade` additionally
  checks the PostgreSQL major; it stages a candidate only, not automatic
  cutover, cross-major migration or a rollback of an already-migrated database.
  No original workspace is deleted. Generated nginx/Valkey configurations are
  rebuilt for the candidate. Managed Wazuh data is separate.
- Linux rootfs import: `deploy.native.linux_install` accepts a verified host
  target only in a dedicated offline Linux VM, as administrator. It imports
  into a fresh directory, not the system root. Existing installation state
  must never be overwritten.
- Windows: after the existing verified WSL import, `python -m deploy.native.wsl_launch`
  launches the unprivileged Demo runtime. WSL and the Windows virtualization
  prerequisites must already be installed; Live LAN forwarding is not enabled.
- macOS: build an architecture-matched Linux kernel, initramfs and ext4 disk
  with `deploy/native/build_vm.sh` on a trusted Linux build machine of matching
  architecture. CI exercises the amd64 appliance with QEMU (no network),
  and compiles/ad-hoc signs the VZ helper on macOS. Use `deploy.native.vm_stage`
  to verify and stage the three files. The helper takes kernel, initrd and disk
  paths; it boots a no-NIC Demo guest with serial output. The fixed-port host loopback UI transport is implemented; physical macOS
  transport testing, Apple Silicon boot evidence, integrated DMG and production
  signing remain required. Do not run with a disk already open by a VM.
- Native managed Wazuh: the guarded `deploy.native.wazuh_install` utility
  checks an independently trusted SHA-512 catalog for the exact 4.14.12
  vendor assistant and offline archive (no target-generated private keys).
  The JSON catalog fields are schema=1, version, target, and files (map of
  the two filenames to SHA-512). The optional privileged installation is only
  permitted in a fresh systemd Linux VM with loopback-only networking. It uses
  the vendor offline all-in-one assistant, logs its secret output privately,
  and checks the four service states. Verify the vendor media and OS dependencies
  independently, and establish TLS/read-only indexer identity before connection.
  Actual 4.14.12 package installation and historical agent enrollment, LAN
  integration and Wazuh backup are not proven by synthetic tests.
- Release: `native-draft-release.yml` can create an unsigned draft prerelease
  from a successful exact-main native run. It verifies each split artifact's
  digest and revision. It never publishes automatically. Release signing,
  dependency license/SBOM review, native platform installers and physical
  acceptance are required before production distribution.

### Standalone host installer entrypoint

The CI host matrix builds a one-file `aegisbridge-native-setup` executable
(`.exe` on Windows) without requiring Python on the installation target.
It has `platform`, `install --media DIR --sha512 DIGEST --location PATH`,
and `launch --location PATH` commands. Linux import/launch additionally needs
administrator privileges and `--approved-dedicated-vm`; Windows uses the fixed
WSL distribution and unprivileged guest account; macOS uses the adjacent
Virtualization helper with an owner-only disk lock. The host installer and media
are separate release assets, and no existing installation is replaced. Only
amd64 runtime and VM media are boot-tested by this revision; compiling the
Apple Silicon host executable does not establish matching ARM64 guest media.
The Linux/Windows demo endpoint remains loopback-only. The macOS helper now includes a fixed-port, loopback-only Virtio socket bridge;
open http://127.0.0.1:8787 after guest startup. The actual physical Mac
transport and browser rendering must still be accepted. No virtual NIC is added.
The draft workflow collects these host executables with the verified media.

### Architecture-matched media and offline recovery increment

- ARM64 Ubuntu hosted runners build their own Linux rootfs and ARM64 kernel,
  initramfs and ext4 guest, run native Demo/Live regression in a disconnected
  namespace, and attempt QEMU ARM64 boot before media collection. AMD64
  coverage remains. The draft workflow expects six runtime targets and five
  host setup packages (Windows host setup is x64; ARM64 WSL guest media is
  separate). These are development artifacts, not signed OS packages.
- Native Linux setup supports `launch --mode live --approved-dedicated-vm`
  in a loopback-only Linux VM. Place owner-only, UID 10001 credential JSON
  inside the guest at `/home/aegis-native/account.json` or
  `/home/aegis-native/wazuh-reader.json` and use `--initial-account` or
  `--wazuh-reader` respectively. Omit the initial input on later launches.
  The guest administrator must install the trusted Wazuh CA at
  `/run/aegis-ca/wazuh.pem` and the indexer certificate must validate for
  `wazuh.indexer`. Linux Live still requires isolation; Windows/macOS Live
  host launch and real authorized LAN integration are not implemented here.
- Prepare independently verified vendor assistant/archive media with
  `python -m deploy.native.wazuh_install DIR --prepare-script-sha512 PIN --prepare-archive-sha512 PIN`.
  The result is a catalog digest, to transfer separately. For matching Debian/
  Ubuntu guest OS dependencies, collect signed vendor-distribution .deb files
  on a clean connected build VM, then use
  `python -m deploy.native.wazuh_dependencies prepare DIR`.
  The install command requires the exact OS/architecture catalog digest,
  fresh staging directory and dedicated-VM approval; apt is run with
  `--no-download --no-remove` and fails if closure is incomplete. This utility
  does not itself acquire or certify the complete vendor dependency closure.
- In the disconnected Wazuh VM, `python -m deploy.native.wazuh_reader`
  provisions a new unique role limited to the three telemetry index families.
  TLS is pinned and the new reader must be denied administrator API access.
  It requires a private administrator identity and actual readable telemetry
  indexes; the administrator credentials never enter AegisBridge.
- `python -m deploy.native.wazuh_recovery backup DIR --approved-dedicated-vm`
  stops the four Wazuh services, captures their data/configuration, validates
  archive paths, records package versions and returns a SHA-512 catalog pin.
  The backup can contain secrets; keep it on owner-controlled encrypted media.
  `restore DIR --sha512 PIN --candidate NEW_DIR --approved-dedicated-vm`
  verifies matching package versions, stages the archive on the same filesystem,
  retains original component directories, restarts services, and attempts
  rollback on a reported failure. A power loss during component swaps is not
  atomic; retain the restore journal and originals and use a VM snapshot before
  real recovery. Cross-version Wazuh upgrades, complete secret dependency
  closure and successful real-package restores remain unverified.
- Windows standalone setup now exposes `windows-prerequisites --msi PATH
  --sha512 PIN` for verified Microsoft Authenticode MSI inspection. Explicit
  `--approved-install` enables the two Windows features with DISM LimitAccess
  and installs the local MSI without reboot. A matching offline component
  source can be supplied with `--source`. Windows feature payload availability
  and MSI architecture/version require real-device acceptance; no MSI is
  downloaded or distributed by this change.
- The draft release workflow binds every expected asset and checksum to the
  exact successful main revision in `native-release.json`. The catalog can
  additionally be checked against an independently trusted Ed25519 public
  key and signature using `deploy.native.release_manifest verify`. This
  is preview byte integrity, not publisher signing/notarization or permission
  to publish. Draft publication remains disabled automatically.

### Native Live integration and release candidate

- Linux Live can use a dedicated, initially disconnected NIC in an explicitly
  approved isolated Wazuh VM. The namespace exposes only TCP 1514 from the
  configured private subnet; the manager, enrollment, indexer and UI remain
  loopback-bound. Stop the relay before repurposing the adapter. The disposable
  namespace test uses synthetic manager bytes, not actual enrolled endpoints.
- Windows WSL and macOS Virtualization.framework now have isolated Live launch
  paths with interactive account creation. The desktop application remains
  disconnected from the LAN; the native Wazuh manager is a separate Linux
  system. Actual Windows/macOS Wazuh telemetry handoff and physical host
  forwarding still require validation and integration.
- The dependency collector resolves signed Ubuntu package indexes on a connected
  build machine and accepts independently pinned vendor media. It does not
  substitute mock media for actual Wazuh packages. Archive the resulting closure
  and its independent digest for offline installation.
- The guarded Wazuh patch-upgrade command supports only forward 4.14.x to
  4.14.12 candidates in an approved cloned VM, retains a cold backup, rejects
  configuration conflicts and does not pretend a downgrade is safe. Real
  package migration and restore need a disposable vendor-equipped VM.
- Integrated per-platform archives include the setup executable and native
  runtime media. The manual production release gate requires exact successful
  main checks, an independently signed release catalog and signed acceptance,
  trusted Windows/macOS publisher signatures and an unchanged draft asset set.
  No signing identity, publisher credential or production approval is fabricated.

### Private desktop Wazuh reader and production candidate

- Explicit opt-in only: provision the restricted native reader on the approved
  Wazuh Linux system, then export its credential and trusted CA with
  `python3 -m deploy.native.reader_media pack /private/reader.bin --reader /private/reader.json --ca /private/wazuh.pem`.
  Keep the envelope private; never add it to Git, CI, a release, or shared media.
- For a dedicated isolated Wazuh LAN, `wazuh_lan --reader-client` accepts
  exactly one approved source IP for TLS port 9200; the default remains closed.
  Establish the actual Windows/macOS source address before granting access.
  After local account setup, use the native launcher's `launch --mode live
  --reader-media /private/reader.bin --reader-address PRIVATE_IPV4` with the
  installed location. WSL uses a fixed private Unix relay; macOS uses a
  read-only credential disk and fixed virtio socket. Neither guest gains
  a general network adapter or relay. TLS verification and the limited reader
  role/denied security administration are mandatory.
- `deploy.native.wazuh_vendor_build` runs only on an approved disposable
  connected Ubuntu builder, requiring independently trusted assistant and
  archive-member SHA512 pins. It emits exact vendor and OS dependency catalogs.
  Build separately on amd64 and arm64. No actual vendor media is bundled in Git.
- `deploy.native.wazuh_acceptance` checks actual installed version, restricted
  reader queries and a disposable alert marker before backup, after restore
  and after a forward patch upgrade on a disconnected cloned systemd VM.
  It does not accept synthetic fixtures as evidence of real vendor acceptance.
- `deploy.native.sign_host` signs Windows/macOS host binaries on the approved
  signing workstation. macOS submits to Apple notarization and checks
  Gatekeeper; bare executables do not have stapled tickets. Offline Gatekeeper
  acceptance remains a physical gate. `deploy.native.production_assemble`
  verifies an independently pinned inventory for all six platform payloads,
  both vendor closures and a trusted catalog signature before generating
  production assets. The existing publication gate remains fail-closed.
- CI exercises synthetic reader handoff, not real endpoint acceptance.
  Actual vendor package bytes, disconnected real-package upgrade/restore,
  Windows/macOS end-to-end telemetry, publisher credentials, offline physical
  installation and release approval are not established by synthetic CI.

### Production disk image and host acceptance

- On the matching macOS signing workstation, run
  `python3 -m deploy.native.macos_dmg build SIGNED_HOST RUNTIME_MEDIA installer.dmg
  --sha512 RUNTIME_CATALOG_PIN --target macos/arm64 --revision EXACT_SHA
  --identity DEVELOPER_ID_CERT_SHA1 --team TEAM_ID --notary-profile LOCAL_PROFILE
  --approved-signing-workstation` (use `macos/amd64` for Intel).
  The developer-signed disk image contains both host binaries, the exact split
  runtime media and digest. The build submits the image to Apple, requires an
  Accepted response, staples and validates the ticket, and compares the mounted
  read-only image with the integrated production ZIP. The physical user must
  still test Gatekeeper with the network disconnected. No identity is generated
  or imported by this command.
- The production assembly input for each macOS target now includes a `dmg`
  SHA512 field and an `installer.dmg` file beside its `host/` and `media/`
  directories. Both architecture DMGs and their digests are required by the
  signed production catalog. Publication independently checks Developer ID,
  the stapled ticket, Gatekeeper and equality of every runtime/host byte with
  the signed ZIP. Do not distribute an unsigned preview as a production image.
  The disk image and ZIP must each fit GitHub's asset limit.
- On the approved desktop, launch Live with the private reader envelope. Use
  `aegisbridge-native-setup verify-live --alert-id SOURCE_ID --agent EXACT_NAME
  --since ISO8601_START` (Windows: use the .exe). This is a local read-only
  check: enter the local operator credentials at the prompt. Supply a benign
  alert's Wazuh source `id` generated after the indicated start time, not the
  OpenSearch document `_id`. The check requires the alert linked to the exact
  active endpoint plus successful, fresh polls of alerts, agents and findings.
  It does not claim that an individual CVE finding was imported or that the
  running host is physically offline. Actual installation and UI acceptance
  remain separate physical gates.
- The manually dispatchable `native-vendor-media.yml` runs on main in the
  protected `native-vendor-build` environment. Supply the reviewed Wazuh
  assistant SHA512, exact public member-manifest JSON and its independent
  SHA512. Run once per architecture. The connected build container receives
  no runtime keys or telemetry; it uploads only the verified public media
  and dependency closure. No acquisition is run without trusted pins.
- The real-package cloned-VM acceptance runner treats the existing OpenSearch
  document `_id` as its marker, checks the restricted reader role, and requires
  exact target central package versions after a forward upgrade. Neither the
  workflow nor the desktop verifier substitutes synthetic data for physical
  acceptance. Signing keys, vendor trust inputs and local acceptance records
  stay with their owner.

### macOS Demo credentials (opt-in, development preview)

Use matching host setup and VM media from the same corrected preview revision.
The initial appliance generated a random Demo administrator password inside
the guest but did not provide a host retrieval path. Install the corrected
media into a **new** private test location (do not overwrite an existing disk).
When the VM is stopped, launch from an interactive local Mac Terminal:

```sh
./aegisbridge-native-setup launch --location "$HOME/AegisBridge-Native-Test-v2" \
  --mode demo --show-demo-credentials
```

After the guest verification succeeds, the helper displays the Demo email and
password directly on the controlling terminal, once per opted-in launch. The
existing password is reused on subsequent boots of that corrected disk.
Do not record/share that terminal or paste the credentials into issue reports.
Regular launches never request credential display. The separate fixed virtio
socket (8790) exists only for this explicit Demo boot; there is no HTTP/TCP
credential endpoint, no generic shell, no host password file, and no credential
in the serial application logs. The guest reports only delivery status.
This flag is not supported in Live mode or on Windows/Linux; the old VM media
cannot deliver the password through this new lane. Physical Mac authentication
and repeated credential retrieval remain acceptance checks.

### Mac preview reliability and local recovery candidate

Use matching host setup and runtime media from the same revision in a new
installation directory. Do not replace a previously installed disk image.
Ctrl-C in the new Mac launcher requests guest shutdown over a fixed virtio lane;
wait until the terminal prompt returns. PostgreSQL performs fast, checkpointed
shutdown. Fresh appliance boots validate and remove only previous-boot runtime
lock files, before services start. PostgreSQL performs its own WAL recovery;
unexpected lock contents fail closed. Startup failure reports a nonzero result
and powers off the guest rather than exiting PID 1.

For a **new** Mac Live account, launch with `--mode live --initial-account`.
The new recovery candidate is written to an exclusive owner-only file in the
installation directory before account activation. Keep it offline only once
the terminal confirms activation. For an existing account with its active
recovery key, stop the VM and use `--mode live --recover-account` instead;
enter the account email, active recovery key and replacement password privately.
Successful reset rotates the recovery key and revokes sessions. Failed attempts
do not activate the candidate. An older installation without an exported key
is not retroactively certified; do not overwrite it.

### Authorized host neighbor discovery (source preview)

From a trusted local source checkout on the **host**, not inside the appliance:

```sh
python3 -m deploy.local.host_discovery --list-interfaces
python3 -m deploy.local.host_discovery --interface en0 --subnet 192.168.1.0/24 --authorized --import-live --interval 60
```

Replace the interface and CIDR with your explicitly approved private LAN.
On Windows use the numeric interface index, on Linux use the interface name.
The optional import is administrator-authenticated against fixed loopback Live
port 8788, with credentials entered privately, and stops when the host process
exits or the session/API fails. No packets are probed, no DNS queries are issued,
and the VM retains its NIC-free boundary. The Asset Inventory shows separately
labeled cached observations, not an automatic Wazuh enrollment. MAC addresses
are optional selected metadata; hostnames and reliable online/disconnected
state are not provided by these caches. Mac support currently covers IPv4.
The source preview does not install this collector as a background service.
