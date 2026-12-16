# AegisBridge

AegisBridge helps security teams track assets, investigate alerts, prioritize vulnerabilities and collect evidence for audits. It brings security operations and governance, risk and compliance (GRC) into one workspace. A separate cyber range catalog maps lab systems and their relationships.

## Run locally

Install Git, Python 3.9+ and Docker with Compose v2.20+ using Linux containers. Start Docker Desktop on Mac or Windows. On Linux start Docker Engine with the Compose plugin. The initial build downloads software. No hosted account is needed to run the app.

```sh
git clone https://github.com/JaiyeofGod/AegisBridge.git
cd AegisBridge
python3 start.py
```

On Windows replace `python3` with `py -3`. Choose a workspace at the Terminal prompt. You can also pass the mode explicitly.

| Workspace | Launch | Open |
| --- | --- | --- |
| Live | `python3 start.py --mode live` | [Local workspace](http://127.0.0.1:8788) |
| Demo | `python3 start.py --mode demo` | [Sample workspace](http://127.0.0.1:8787) |

**Live** starts empty. Enter your administrator email, display name, organization and password in Terminal. On later starts the launcher skips setup. Keep the recovery file private. Monitoring stays off until you connect a source.

**Demo** uses simulated records. Sign in as `amara.okonkwo@aegisbridge.example` with the password from `python3 start.py password`. Previous demo installs retain their data and credentials.

Use `python3 start.py stop --mode live` to stop without deleting data. Substitute `status` or `logs` to troubleshoot. Switch by stopping one workspace and starting the other. Each has separate database and file volumes, cookies, local configuration and ports. Keep both `.env.aegis-*.local` files private and backed up with their respective volumes.

## Recover the local administrator account

Keep the active `~/.aegisbridge/recovery-*.txt` file in private offline storage. The file contains a single-use key. Anyone with the key and local Docker access could reset your password. Do not send it in a screenshot or commit it. The database stores a verifier. Losing both the key and password prevents this recovery method.

With Live running, use `python3 start.py reset --mode live`. Enter your email, paste the key at the hidden prompt and choose a new password. Success revokes sessions and replaces the key. Keep the file marked active. If a reset fails, retain the previous file. A pending file alone does not confirm success. Restoring an older database backup also restores its older verifier.

## Import findings

In Live mode, an administrator can use **Vulnerability management → Import findings**. The import accepts CSV with a `hostname,cve,title` header (title optional), a JSON array with the same keys, Wazuh indexer hits, or CVE references from Nessus and OpenVAS XML. The limit is 2 MB and 1,000 rows. XML entries without a host and CVE are skipped. Each unique hostname and CVE pair is added once. Reimports preserve existing remediation decisions. Missing rows do not close findings.

## Optional local Wazuh monitoring

Use an existing self-hosted Wazuh deployment and enroll devices with its manager. The launcher does not install an agent or Wazuh server. Use unique agent names. The inventory matches lowercase names to hostnames. Use the same names for manual imports.

1. Stop Live before changing network options. Edit the existing entries in `.env.aegis-live.local` without changing the generated database, storage or session secrets.
2. Set `LIVE_WAZUH=true`, `LIVE_INDEXER=https://indexer.example.internal:9200`, `LIVE_READER` and `LIVE_PASSWORD`. Use a read-only account for `wazuh-alerts*`. Use your own HTTPS hostname reachable from Docker. Single-quote passwords in the Compose environment file to preserve literal dollar signs.
3. For agent status, set `LIVE_MANAGER` to your manager API HTTPS origin, plus `LIVE_MANAGER_USER` and `LIVE_MANAGER_PASSWORD` for a read-only agent account. Otherwise device activity comes from alerts.
4. For vulnerability sync, set `LIVE_FINDINGS=true` and allow the reader to read `wazuh-states-vulnerabilities*`. If needed, put your public CA certificate bundle in `deploy/local/certs/wazuh.pem`. Never put private keys there. Hostnames must match certificates.
5. Start Live again. Check the connection status in Assets or Vulnerability management after five minutes. Agent states reflect the last poll. Check freshness before relying on them.

Each five-minute poll handles up to 500 recent alerts and the first 1,000 agents and 1,000 CVE documents. Larger inventories need pagination before relying on complete coverage. Repeated pages can omit later records. This is a local preview.

## Optional public CVE updates

Live starts with an internal backend network. Enabling Wazuh or setting `LIVE_FEEDS=true` allows outbound networking. Only enable feeds if you permit external CVE queries. The existing daily worker uses NVD, CISA KEV and FIRST EPSS at 06:00 UTC. Queries can disclose tracked CVE IDs. Leave feeds disabled to use local records alone. Stop and restart Live after changing these settings.

## Other installation options

- [Desktop preview](desktop/README.md) for an existing hosted service. Package manager releases are pending.
- [Production deployment with Coolify](docs/deployment/COOLIFY_DEPLOYMENT.md) for a shared server.

## Verify an installation

Every successful launcher start runs read-only checks before displaying the URL. Repeat them offline with `python3 start.py test --mode live` or `python3 start.py test --mode demo`. With both environments configured, `python3 start.py test` defaults to Live. The checks verify running services, Alembic migration heads, the UI bundle, API health, database, Valkey, object storage and anonymous access restrictions. A failure exits nonzero and leaves your volumes intact. Inspect `python3 start.py logs --mode live` or the equivalent Demo logs. There is no automatic rollback.

### Separate deployment pipeline

The **Post-deployment smoke tests** workflow runs on pushes to main, the local Live feature branch, release branches, version tags, same-repository pull requests targeting main and manual dispatch. GitHub coordinates jobs. The test workloads and detailed artifacts stay on the runner. No job connects to an installed user workspace.

Use a dedicated disposable Linux runner labeled `aegis-smoke`, with Docker Compose v2, Git, Python 3.11+ and Python Playwright with Chromium and FFmpeg installed. Reserve ports 8787 and 8788. Isolate the runner from real accounts, service credentials and production networks. Configure required reviewers for the `smoke-isolated` environment before allowing untrusted changes. Use an isolated report directory mounted at `AEGIS_REPORT_DIR` to retain reports across VM disposal. This workflow does not configure branch protection or release approval rules.

To reproduce the job on a fresh disposable checkout, run these commands from its root.

```sh
python3 -m pip install playwright==1.62.0
python3 -m playwright install --with-deps chromium
python3 tests/deployment_smoke.py
```

The suite creates randomly named Compose projects and temporary credentials. It tests Demo login, then upgrades a separate Live project using the same temporary volumes. It uses the previous push or pull request base when compatible, otherwise the previous commit or a same-version rebuild. It checks authentication, imports, recovery, session invalidation, mocked Wazuh sync and browser navigation. It removes its test stacks and volumes on exit. Discard the entire runner after cancellation.

Open `smoke-results/index.html` for timings and results. Browser failures can include a screenshot, video and trace. Treat these as private because traces may include disposable session cookies. Use a fresh checkout for each run. Only the check summary goes to the GitHub job summary. Fast verification tests run with `python3 -m unittest discover -s tests -p test_deployment_verify.py`.
