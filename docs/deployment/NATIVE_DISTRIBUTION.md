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
  native desktop installation. A Windows-target rootfs is not published yet.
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

A native Live deployment is deliberately refused in this increment: the
current Live API validator requires the established private Compose topology.
The native replacement must prove equivalent isolation, not weaken validation
or silently bypass it. The existing Docker Demo/Live release path remains
unchanged. No production readiness or whole-phase completion is claimed.
