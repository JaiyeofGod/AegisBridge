# AegisBridge

A local-first cybersecurity platform for households, security learners, researchers, and small organizations. AegisBridge connects security operations with governance, risk, and compliance (GRC) so users can understand and manage security on their own authorized network.

**Development preview** — local Demo and Live workspaces are operational. Production signing, full offline media distribution, physical installation acceptance, and remaining vulnerability remediation are not yet complete.

## What it does

- **Asset inventory and monitoring:** Wazuh agents, device health, vulnerability findings, and authorized network observations.
- **Security operations:** alert triage, MITRE ATT&CK mapping, scheduled Sigma metadata review, incident workflows, and evidence.
- **Governance and risk:** control references, policies, vendor assessments, access reviews, and audit trails.
- **Local research:** approved dataset imports, reproducible experiments, and isolated cyber-range catalog.
- **Security assurance:** verified offline media, backups, rollback, vulnerability scanning, and software bills of materials (SBOMs).

Wazuh remains the authoritative telemetry system. AegisBridge is not a replacement SIEM and does not perform unauthorized network monitoring.

## Quick start

**Source-install prerequisites:** Git, Python 3.9+, and Docker with Compose v2.20+ (Linux containers). Start Docker before running the launcher. The initial build needs internet access to obtain dependencies.

```sh
git clone https://github.com/JaiyeofGod/AegisBridge.git
cd AegisBridge
python3 start.py --mode demo
```

On Windows use `py -3` instead of `python3`.

| Workspace | Launch | Open |
| --- | --- | --- |
| Demo (synthetic data) | `python3 start.py --mode demo` | [127.0.0.1:8787](http://127.0.0.1:8787) |
| Live (local data) | `python3 start.py --mode live` | [127.0.0.1:8788](http://127.0.0.1:8788) |

- **Demo:** sign in as `amara.okonkwo@aegisbridge.example`; get the password with `python3 start.py password`.
- **Live:** create your local administrator at the terminal prompt. Keep the recovery file private. Monitoring is opt-in.
- **Offline restart:** after a successful build, add `--offline` to start cached images without pulling updates.
- **Stop / diagnose / verify:** `python3 start.py stop --mode live`, `logs`, `status`, or `test` (substitute `demo` as needed). Stopping does not delete data.

For graphical installation, see the [native setup preview](docs/deployment/SOURCE_AND_LOCAL_SETUP.md#graphical-local-setup-preview). Prepared, verified release media can include runtime and application components; complete vendor prerequisites and signed production installers remain pending.

Demo and Live use separate storage, accounts, configurations and ports. Never share local secrets or recovery keys.

## Architecture

React + TypeScript (Vite) · FastAPI + Python · PostgreSQL · Valkey · Celery · SeaweedFS · Docker Compose · Wazuh · optional Suricata and pySigma

```text
apps/       Web and API
deploy/     Local deployment, installers and assurance
desktop/    Desktop launcher
migrations/ Database migrations
tests/      Unit, integration and deployment checks
docs/       Architecture, operations, project and security documentation
```

## Documentation

| Topic | Guide |
| --- | --- |
| Installation, recovery, Wazuh and endpoint onboarding | [Detailed setup and operations](docs/deployment/SOURCE_AND_LOCAL_SETUP.md) |
| Offline archives, updates and backups | [Offline operations](docs/deployment/OFFLINE_OPERATIONS.md) |
| Persistent sensors, OpenWrt and Sigma | [Unattended assurance](docs/deployment/UNATTENDED_ASSURANCE.md) |
| Architecture and API | [Architecture](docs/architecture/ARCHITECTURE.md) · [API contracts](docs/api/API_CONTRACTS.md) |
| Security | [Security requirements](docs/security/SECURITY_REQUIREMENTS.md) · [Threat model](docs/security/THREAT_MODEL.md) · [Local assurance](docs/security/LOCAL_ASSURANCE.md) |
| Roadmap and verified progress | [Roadmap](docs/project/ROADMAP.md) · [Project status](docs/project/PROJECT_STATUS.md) |
| All documentation | [Documentation index](docs/README.md) |

## Verification

```sh
python3 -m unittest discover -s tests -p 'test_deployment*.py' -v
python3 start.py test --mode live
```

[GitHub Actions](https://github.com/JaiyeofGod/AegisBridge/actions) runs disposable integration, deployment, security, and installer packaging checks. CI results are not physical-device or production acceptance.

Local-first distribution is governed by [ADR-022](docs/decisions/ADR-022-local-only-distribution.md). No hosted account, external identity provider, or customer telemetry is required for installed operation.
