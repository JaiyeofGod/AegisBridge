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
  checks an independently trusted SHA-512 catalog for the exact 4.14.9
  vendor assistant and offline archive (no target-generated private keys).
  The JSON catalog fields are schema=1, version, target, and files (map of
  the two filenames to SHA-512). The optional privileged installation is only
  permitted in a fresh systemd Linux VM with loopback-only networking. It uses
  the vendor offline all-in-one assistant, logs its secret output privately,
  and checks the four service states. Verify the vendor media and OS dependencies
  independently, and establish TLS/read-only indexer identity before connection.
  Actual 4.14.9 package installation and historical agent enrollment, LAN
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
