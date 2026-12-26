# AegisBridge — detailed local setup and operations

> Preserved operational reference from the former root README. Some historical preview limitations and hosted-service references are retained for context; the [current local-only product policy](../decisions/ADR-022-local-only-distribution.md), [roadmap](../project/ROADMAP.md), and [unattended assurance guide](UNATTENDED_ASSURANCE.md) take precedence.

AegisBridge helps security teams track assets, investigate alerts, prioritize vulnerabilities and collect evidence for audits. It brings security operations and governance, risk and compliance (GRC) into one workspace. A separate cyber range catalog maps lab systems and their relationships.

## Run locally (developer/source preview)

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

After an initial successful build, use `python3 start.py --mode live --offline` (or `--mode demo --offline`) to start cached images without registry access. This does not install updates; run normal startup when online to build current source. If required images are missing, offline startup fails rather than downloading them.

**Live** starts empty. Enter your administrator email, display name, organization and password in Terminal. On later starts the launcher skips setup. Keep the recovery file private. Monitoring stays off until you connect a source.

**Demo** uses simulated records. Sign in as `amara.okonkwo@aegisbridge.example` with the password from `python3 start.py password`. Previous demo installs retain their data and credentials.

Use `python3 start.py stop --mode live` to stop without deleting data. Substitute `status` or `logs` to troubleshoot. Switch by stopping one workspace and starting the other. Each has separate database and file volumes, cookies, local configuration and ports. Keep both `.env.aegis-*.local` files private and backed up with their respective volumes.

### Graphical local setup (preview)

For a fresh installation, with a trusted local Linux-container Docker engine and
Compose already running, launch the source preview with `python setup_gui.py`
(Python with Tk required). The standalone Windows, macOS and Linux packaging
workflow builds the same wizard with its Python/Tk runtime included and wraps it as
Windows EXE, macOS DMG (Intel and Apple silicon), or Linux DEB previews. These
are not signed production installers; manually dispatched builds retain test artifacts.

Select Live or Demo, the local application image bundle folder and its separately
trusted manifest SHA-512. For Live, enter the first local administrator details.
The wizard verifies exact image identities and configuration, starts without
pulling or building, and checks service health before offering the local URL.
It refuses an existing source-launcher workspace; do not use it to migrate your
existing lab. Private configuration and recovery files remain in
`~/.aegisbridge/desktop-install`. Back up the recovery file offline. Graphical password recovery and data-preserving service controls are available.
The preview does not automatically migrate existing installations. Signed production delivery, configuration/dependency migrations and real-device acceptance remain pending.
Windows file protection uses the user's existing home directory ACLs.

### Versioned offline release media (preview)

A release preparer can assemble one platform-specific folder from trusted
installer, application-image, Docker-runtime and (Linux only) Wazuh media.
The folder contains an independently authenticated `release.json` catalog:

- `installer/`: the native EXE, DMG or DEB for the selected platform.
- `application/`: exact application image archive and manifest.
- `runtime/`: vendor runtime files and runtime manifest.
- `wazuh/`: pinned Wazuh image archive and source configuration (Linux).

On a trusted build computer, first obtain the existing component manifests,
native setup package and third-party runtime packages through authorized
channels. Preserve the independent SHA-512 values. Assemble with:

```sh
python3 -m deploy.local.release_media assemble ./release-0.1.0-windows \
  --version 0.1.0 --revision EXACT_SOURCE_COMMIT_SHA \
  --target windows/amd64 \
  --application ./app-media --application-sha512 TRUSTED_APP_DIGEST \
  --runtime ./runtime-media --runtime-sha512 TRUSTED_RUNTIME_DIGEST \
  --installer ./AegisBridgeSetup-windows.exe --installer-sha512 TRUSTED_INSTALLER_DIGEST
```

For Linux add `--wazuh ./wazuh-media --wazuh-sha512 TRUSTED_WAZUH_DIGEST`
and select `linux/amd64`. macOS targets are `macos/amd64` and `macos/arm64`;
use the matching native DMG. Verify the completed folder with
`python3 -m deploy.local.release_media verify ./release-0.1.0-windows --sha512 TRUSTED_RELEASE_DIGEST --target windows/amd64`.
Assembly copies only explicitly allowed payloads, verifies staged bytes and
refuses an existing destination. It does not download, publish, execute or
redistribute vendor software.

On the target, independently verify the native installer before running it,
then select **Use release media** in the installed GUI and enter the separately
trusted release digest. The app, runtime and Linux monitoring components are
selected automatically. **Check prerequisites** verifies the local Docker
engine, Compose, minimum CPU/RAM, platform and host staging capacity; the
daemon's own disk capacity still needs sufficient space. Each actual import or
runtime installation verifies its staged bytes again. **Install Docker** and
**Set up monitoring** still require explicit permission.

This is an assembly and guided-install preview, not a signed production
distribution. Complete vendor dependencies (including virtualization and OS
dependencies), licensing, offline feed data, physical installation and actual cross-platform upgrade/rollback
acceptance still require independent validation. No release archive is
automatically published or downloaded.

### One-command Windows setup from prepared release media (preview)

From a trusted local copy of the setup tooling, use Windows PowerShell:

```powershell
.\deploy\local\packaging\install-windows.ps1 -Release 'E:\AegisBridge-release' -Sha512 TRUSTED_RELEASE_DIGEST
```

Here the folder and digest are supplied by the release preparer. The bootstrap
verifies the independently trusted catalog, stages and checks the native
installer, and launches it with the local release selected. Leave the launch
option selected on the native installer's finish page. No separate Docker
download, Git clone, Python installation or online package lookup is needed on
the target **when complete runtime media and OS prerequisites are present**.
For an already installed setup GUI, supply `--release PATH --release-sha512 DIGEST`
to select the same verified media on any supported platform.

Enter your local account details and choose **Verify and install**. If the local
Docker executable is missing, the wizard offers the runtime installer included
in the verified media. Vendor terms, administrator approval, OS prerequisites
and possible reboot still apply. The wizard clears passwords before runtime
installation; after the runtime is ready, launch the wizard with the same
release again and enter the account details. An existing but stopped engine
must be started; setup will not replace it automatically.

This preview does not distribute Docker Desktop or other vendor components
without authorization, does not remove the underlying container engine, and
does not yet publish a WinGet or Homebrew package. A signed release with
authorized complete vendor payloads is required before a public download
command can be offered.

### Local Docker prerequisite installer

Choose **Install Docker** in the setup wizard. Supply an independently obtained
vendor runtime folder and the separately trusted SHA-512 of its `runtime.json`:

```json
{"format":1,"platform":"windows/amd64","files":{"Docker Desktop Installer.exe":"<128 hex SHA-512>"}}
```

For macOS use `macos/amd64` or `macos/arm64` with `Docker.dmg`; for supported
Debian/Ubuntu hosts use `linux/amd64` or `linux/arm64` with the Docker Engine,
CLI, containerd, Compose DEBs and every required offline dependency. Obtain
vendor software and verification material from a trusted build computer.
The wizard stages and checks each file before execution. It never downloads
a runtime, accepts vendor terms, silently enables virtualization, or grants
root-equivalent Docker group membership. Windows WSL2, OS virtualization and
vendor prerequisites may require separate approval or reboot. The installer
invocation is a preview, not yet a validated native offline installation.

### Local maintenance and backups

The GUI can start/stop/status, remove service containers without volumes,
reset the Live account with the current recovery key, and create a cold
application backup after stopping the workspace. Private backups are under
`~/.aegisbridge/backups` and include database, object storage, environment
and recovery files. Keep them offline and private; they contain sensitive
credentials and data. Save the displayed manifest SHA-512 separately.
Restore only into an unused workspace with matching verified cached images.
The restore refuses existing application resources, verifies file hashes and
rejects unsafe tar entries before creating volumes. It does not restore Wazuh
data or perform a schema upgrade; failed partial restores require explicit
local intervention. Do not use the wizard to modify an existing source-based lab.

### Cold offline application updates and rollback (preview)

For a wizard-managed installation, select trusted media containing new app
images for the **same platform and Compose configuration**. Stop both Live
and Demo (if installed). Run **Stage offline update** with the trusted image
manifest digest, then **Start** each workspace and verify sign-in, data and
services. Use **Finish update** only after verifying all affected workspaces.

The updater refuses existing non-wizard resources, running workspaces, changes
to shared PostgreSQL/Valkey/SeaweedFS image identities and configuration changes.
It creates a persistent recovery journal, retains old application images under
local rollback aliases and clones each database/object volume through a
read-only source mount before importing new images. Database migrations run
only on the new generation. There is no volume deletion or network access.

To undo an update, stop both workspaces and choose **Roll back update**. This
selects the old images and original data volumes. Changes made after the update
remain in the newer volumes; they are not merged back into the old database.
An interrupted update refuses normal workspace startup until rollback succeeds.
After rollback, start and verify each workspace, then finish the operation.
The wizard retains previous generations and update history; it does not prune
or automatically reclaim disk space. Save independently verified cold backups
and recovery keys separately.

This is a same-configuration update preview, not a general database/dependency
migration engine. Wazuh data remains independently owned by its managed stack;
combined Wazuh backup/restore is still pending. Old setup executables are
blocked by the new persistent advisory lock; an interrupted legacy setup lock
is deliberately not auto-removed.

### Offline managed Wazuh preview (Linux host)

On a trusted connected build host, obtain the Wazuh Docker source at pinned
commit `08ed8401c0c2d15af5dbf9d165e0dfa0ff604878`, pull the pinned manager,
indexer, dashboard and certificate generator images, then:

```sh
python3 -m deploy.local.offline_wazuh export --directory ./wazuh-media --upstream-checkout /path/to/wazuh-docker
```

Carry the media and separately authenticated manifest SHA-512 to the local host.
On a fresh Linux installation, explicitly run:

```sh
python3 -m deploy.local.offline_wazuh prepare --directory /path/to/wazuh-media --manifest-sha512 TRUSTED_SHA512 --apply
python3 -m deploy.local.offline_wazuh start --apply
```

The Linux setup GUI also offers **Set up monitoring** for a wizard-installed Live workspace: it uses the same verified media, creates separate private managed state, and connects the worker using strict TLS. It refuses existing source-based installations. Combined Wazuh/application backup is deliberately refused until supported.

The target needs no Git checkout or downloaded certificate script. It generates
new private certificate keys with bundled OpenSSL in a network-disabled
container, uses verified cached images, and keeps the Wazuh backend network
internal. Existing managed resources are refused. The offline profile disables
online vulnerability feed refresh; verified offline CTI feeds, full Wazuh backup/restore and cross-platform physical acceptance remain pending.

## Recover the local administrator account

Keep the active `~/.aegisbridge/recovery-*.txt` file in private offline storage. The file contains a single-use key. Anyone with the key and local Docker access could reset your password. Do not send it in a screenshot or commit it. The database stores a verifier. Losing both the key and password prevents this recovery method.

With Live running, use `python3 start.py reset --mode live`. Enter your email, paste the key at the hidden prompt and choose a new password. Success revokes sessions and replaces the key. Keep the file marked active. If a reset fails, retain the previous file. A pending file alone does not confirm success. Restoring an older database backup also restores its older verifier.

## Import findings

In Live mode, an administrator can use **Vulnerability management → Import findings**. The import accepts CSV with a `hostname,cve,title` header (title optional), a JSON array with the same keys, Wazuh indexer hits, or CVE references from Nessus and OpenVAS XML. The limit is 2 MB and 1,000 rows. XML entries without a host and CVE are skipped. Each unique hostname and CVE pair is added once. Reimports preserve existing remediation decisions. Missing rows do not close findings.

## Managed Wazuh provisioning (preview)

On a dedicated Linux or macOS Docker host (Windows: WSL2 with Docker integration and a private Linux home), opt in to the version-pinned Wazuh 4.14.12 stack:

```sh
python3 -m deploy.local.wazuh preflight
python3 -m deploy.local.wazuh prepare
python3 -m deploy.local.wazuh start
python3 -m deploy.local.wazuh status
```

The first preparation downloads the pinned upstream Docker configuration and images, generates local credentials and certificates, and keeps everything under your private home directory, outside the AegisBridge repository. The resource check requires four Docker CPUs, 8 GiB Docker RAM, 50 GiB free host storage, and the indexer kernel limit. Docker Desktop also needs enough space in its disk image. Prefer the dedicated lab host, not a memory-constrained laptop. Wazuh's own software and vulnerability updates require outbound connections. Only the agent telemetry listener and dashboard bind to loopback; manager API and enrollment ports are not published. The manager's automatic enrollment is disabled. Do not expose the dashboard or any manager port to LAN or internet. This is a preview, not a hardened production Wazuh deployment; the manager API built-in accounts require separate review before any broader access.

After initializing Live once, stop it without removing volumes. Connect the managed read-only indexer and restart Live:

```sh
python3 start.py stop --mode live
python3 -m deploy.local.wazuh connect
python3 start.py --mode live
python3 start.py check-wazuh --mode live
```

This uses a private Docker network, trusts the generated public CA, preserves existing application secrets and refuses to overwrite an external integration. It does not enable manager status or vulnerability polling automatically. The alert index may be absent until the first event; a failed connection check is not a successful deployment. The reader is read-only across the dedicated indexer, not a production least-privilege role. Use `python3 -m deploy.local.wazuh stop` to stop without removing volumes. Never delete the private provisioning directory or its volumes to fix a startup failure.

On an authorized endpoint, detect the exact native package for its OS and CPU:

```sh
python3 -m deploy.local.agent plan
```

Download the matching 4.14.12 package and its SHA-512 from the official Wazuh distribution. In an administrator terminal, install the verified package using `python3 -m deploy.local.agent install --package PATH --sha512 VENDOR_SHA512 --apply` (Windows: `py -3`). This refuses existing agent installations, verifies the exact staged bytes, and does not pass enrollment credentials or start monitoring automatically. On Windows, use native Python to install the Windows agent, not WSL. On the managed server, run `python3 -m deploy.local.wazuh enroll` in a private terminal to create and extract a manual client key using the vendor tool; run `python3 -m deploy.local.wazuh agents` to check registered agents. Import the key privately via the native agent tool, configure the local manager address and start the agent following the pinned 4.x vendor instructions. No LAN access is configured by this preview, so this only supports same-host telemetry until an explicit network design is approved.

For a new authorized device, the local manager can generate a key without displaying it:

```sh
python3 -m deploy.local.wazuh register --name my-device --apply
```

Use a unique lowercase name (letters, digits, hyphens; at most 63 characters). The command confirms registration in the manager database and writes a new mode-0600 key file in the private `~/.aegisbridge/enrollment/` directory. It refuses existing names and files and does not open any additional ports. Import the key in a private terminal; never paste it into support chats or commit it. If registration fails, inspect `agents` before retrying; a manager identity may already have been created. The command never automatically deletes manager identities. Existing agents do not need re-enrollment.

For a newly installed, inactive pinned Linux agent on the same host, the private file can be imported without displaying the key:

```sh
sudo python3 -m deploy.local.agent enroll --key-file "$HOME/.aegisbridge/enrollment/my-device.key" --apply
python3 -m deploy.local.wazuh agents
```

This requires explicit administrator approval, refuses existing agent identities, accepts only the default local TCP listener, preserves a configuration backup, and starts the agent only after reading back the imported identity. If anything fails, inspect the local agent before retrying. The Live asset inventory's Add device guide builds these commands without accessing the manager, Docker socket or enrollment key. Windows and macOS also have native setup paths below. All remote devices require an explicitly configured isolated lab network.

Manager API credential hardening and broader telemetry validation remain separate steps. Do not open enrollment ports or install a monitoring agent on someone else's endpoint. See the [dedicated lab runbook](../lab/LENOVO_WAZUH_SETUP.md) for the version-pinned manual checkpoint.

## Offline endpoint media (preview)

Monitored endpoints do not need Docker, a source checkout, or an Internet connection. On a trusted preparation machine, build the matching native helper (on Linux/macOS, `python -m PyInstaller --onefile --name AegisBridgeAgent --paths . deploy/local/agent.py`; on Windows use `deploy/local/windows-agent.ps1`). Native helper builds are also checked by the packaging workflow; an explicitly dispatched preview build can be downloaded as a workflow artifact. No production signing or vendor redistribution is implied. Obtain the official pinned native Wazuh agent package for the target and its authenticated vendor SHA-512 separately. Obtain the independently authenticated helper SHA-512 from the trusted build/release preparer. Do not compute a trust digest from untrusted media.

On the preparer, assemble a new directory containing just the helper, native package and a catalog:

```bash
python3 -m deploy.local.endpoint_media assemble endpoint-kit --target linux/amd64 --helper dist/AegisBridgeAgent --helper-sha512 TRUSTED_HELPER_SHA512 --package /trusted/path/wazuh-agent_4.14.12-1_amd64.deb --package-sha512 VENDOR_SHA512
python3 -m deploy.local.endpoint_media verify endpoint-kit --target linux/amd64 --sha512 TRUSTED_CATALOG_SHA512
```

Targets: `windows/amd64`, `macos/amd64`, `macos/arm64`, `linux/amd64`, `linux/arm64`. The media catalog binds filenames, target and digests. No private key or workspace file belongs in this directory. Transfer the kit locally and separately transfer the enrollment key using the private procedure below. Convey the trusted catalog/helper/package digests through an independent authenticated channel.

Before running the helper, check its SHA-512 against the independently trusted helper digest using `sha512sum` (Linux), `shasum -a 512` (macOS), or `Get-FileHash -Algorithm SHA512 -LiteralPath .\windows-agent.ps1` (Windows). Do not execute a mismatched helper. From the verified kit directory, on Linux/macOS, run the native helper (set executable permission if needed):

```bash
sudo ./AegisBridgeAgent setup --package ./PINNED_PACKAGE --sha512 VENDOR_SHA512 --key-file /private/path/endpoint.key --manager-ip MANAGER_LAB_IPV4 --apply
```

On Windows, use elevated PowerShell from the verified kit directory:

```powershell
.\windows-agent.ps1 -Package .\wazuh-agent-4.14.12-1.msi -Sha512 VENDOR_SHA512 -KeyFile (Read-Host "Private key file path") -ManagerIp MANAGER_LAB_IPV4 -Apply
```

Use your real isolated manager address and actual verified native package filename. The native helper stages and verifies the package again, refuses existing identities, requires explicit elevation and validates the private key and local route. No download argument is used. On the managed server, confirm the registered name and ID printed during registration:

```bash
python3 -m deploy.local.wazuh wait-agent --name my-device --agent-id 001 --wait-seconds 120
```

This is read-only and returns nonzero if the exact registered identity is not Active within the wait period. A running local service alone does not imply connectivity. Retry monitoring without creating another agent. A failed or interrupted install may require manual local inspection; do not erase an existing key. Physical offline enrollment and supported distribution dependencies remain acceptance gates.

## Isolated multi-VM enrollment (preview)

Use a separate VirtualBox **Internal Network** adapter on each authorized VM, with unique static private IPv4 addresses on the same subnet and no gateway or default route on that adapter. Do not use a bridged, public, corporate, or NAT adapter for this listener. The CLI checks the adapter and direct subnet but cannot prove the hypervisor's isolation: you must verify it. Keep the existing NAT adapter for software updates if needed. Example addresses below are illustrative, not your actual addresses.

On the managed Linux server, after confirming the isolated adapter's address:

```sh
python3 -m deploy.local.wazuh stop
python3 -m deploy.local.wazuh enable-lab-network --bind-ip 192.168.56.10 --isolated-lab --apply
python3 -m deploy.local.wazuh start
python3 -m deploy.local.wazuh register --name linux-lab-02 --agent-ip 192.168.56.11 --apply
```

Only TCP 1514 gains an additional binding; loopback remains available for existing agents. All manager API, enrollment and indexer ports remain unpublished; dashboard stays loopback-only. This does **not** create firewall rules; hypervisor isolation is required. The new agent's key is restricted to its chosen source IP. Transfer the private key file using an authorized secure local method (not a chat, repo or public share). On the **new** Linux endpoint, install the verified pinned package first, then:

```sh
sudo python3 -m deploy.local.agent enroll --key-file /private/path/linux-lab-02.key --manager-ip 192.168.56.10 --apply
```

The installer verifies that the key's assigned IPv4 and manager are directly attached through the isolated adapter. Check `python3 -m deploy.local.wazuh agents` on the manager. Never reuse an existing agent identity. To return to loopback-only operation, stop managed Wazuh, run `python3 -m deploy.local.wazuh disable-lab-network --apply`, then start it again. No volumes or keys are deleted; remote agents will lose reachability.

## Guided Windows and macOS setup (preview)

Use **Assets → Add device** in Live mode to select the endpoint OS, enter its unique name, enter the manager and endpoint lab IPv4 addresses, confirm authorization, and copy the generated local commands. The display never receives or transfers enrollment keys. Confirm the isolated VM adapter and source-restricted registration using the previous section. Keep existing active agents unchanged.

On the new endpoint, the setup command downloads the pinned vendor package and published SHA-512 over HTTPS from the official distribution. No enrollment key or monitoring data is sent in these requests. For offline setup, supply the package and independently obtained checksum instead. Use a local AegisBridge checkout and an administrator terminal. The scripts refuse existing identities, refuse a different configured manager, validate direct private routing, and do not use remote execution.

**Windows x64 — PowerShell (no Python needed):**

```powershell
.\deploy\local\windows-agent.ps1 -Download -KeyFile (Read-Host "Private key file path") -ManagerIp 192.168.56.10 -Apply
```

The official filename is `wazuh-agent-4.14.12-1.msi`. The script verifies a staged copy's SHA-512 and Windows Authenticode publisher, opens the vendor installer for review, imports the private key locally, preserves the configuration backup, and starts the service. On an already installed but stopped, unenrolled pinned agent, omit `-Download` and any manual package arguments. Restrict the transferred key file ACL to your account, SYSTEM and Administrators. The installed empty client.keys file must also have a private ACL. If a safety check fails, inspect the local installation; do not delete keys or change permissions broadly. No execution-policy bypass is required or recommended.

**macOS — Terminal with Python 3.9+** (Intel or Apple Silicon):

```sh
python3 -m deploy.local.agent plan
sudo python3 -m deploy.local.agent setup --download --key-file /private/path/endpoint.key --manager-ip 192.168.56.10 --apply
```

For offline installation replace `--download` with `--package PATH --sha512 VENDOR_SHA512` (Windows: `-Package PATH -Sha512 VENDOR_SHA512`). Use the package filename printed by `plan`. The script checks the official package checksum and trusted signature, requires an inactive pinned agent, imports the private key via vendor tooling without command-line secrets, and bootstraps the vendor launch daemon. For an already installed but inactive, unenrolled agent use `enroll` instead of `setup` and omit the package and checksum arguments. Use mode 0600 for the private transferred key. Linux also supports the same combined `setup` command. For all platforms, use your actual lab IPv4 addresses, then verify **Active** via `python3 -m deploy.local.wazuh agents` on the server. A running service does not prove connectivity. The Windows and macOS automation is a preview pending real endpoint validation; CI uses disposable fixtures and does not install real agents on those runners.

## Enable managed inventory and vulnerability synchronization

After connecting the managed Wazuh indexer, stop Live and opt in to both read-only polls:

```sh
python3 start.py stop --mode live
python3 -m deploy.local.wazuh enable-sync
python3 start.py --mode live
python3 start.py check-wazuh --mode live
```

This preserves credentials, volumes and existing agents. Every five minutes the worker reads the newest Wazuh dashboard monitoring snapshot per agent (within 30 minutes) and vulnerability CVEs via the existing indexer reader. The dashboard must be running and successfully publishing monitoring data; the vulnerability scanner must have populated its index. No manager API credential, Docker socket, new listener or external CVE query is added. An empty or missing monitoring index cannot establish a fresh agent status; existing inventory is retained. Missing vulnerability rows never close findings. Agent inventory scans are bounded at 10,000 visible identities and fail safely if incomplete; vulnerability scans process up to 1,000 distinct endpoint/CVE pairs per poll and resume with a persisted continuation key. Partial results are marked partial. For unavailable sources inspect the local Wazuh services; do not delete volumes.

## Optional local Wazuh monitoring

Use an existing self-hosted Wazuh deployment and enroll devices with its manager. The launcher does not install an agent or Wazuh server. Use unique agent names. The inventory matches lowercase names to hostnames. Use the same names for manual imports.

1. Stop Live before changing network options. Edit the existing entries in `.env.aegis-live.local` without changing the generated database, storage or session secrets.
2. Set `LIVE_WAZUH=true`, `LIVE_INDEXER=https://indexer.example.internal:9200`, `LIVE_READER` and `LIVE_PASSWORD`. Use a read-only account for `wazuh-alerts*`. Use your own HTTPS hostname reachable from Docker. Single-quote passwords in the Compose environment file to preserve literal dollar signs.
3. For agent status, set `LIVE_MANAGER` to your manager API HTTPS origin, plus `LIVE_MANAGER_USER` and `LIVE_MANAGER_PASSWORD` for a read-only agent account. Otherwise device activity comes from alerts.
4. For vulnerability sync, set `LIVE_FINDINGS=true` and allow the reader to read `wazuh-states-vulnerabilities*`. If needed, put your public CA certificate bundle in `deploy/local/certs/wazuh.pem`. Never put private keys there. Hostnames must match certificates.
5. Start Live again. Run `python3 start.py check-wazuh --mode live` to check read access to the configured Wazuh sources from the running worker. This does not enroll devices, import data or display credentials. An empty index can pass; confirm actual telemetry separately. Check the connection status in Assets or Vulnerability management after five minutes. Agent states reflect the last poll. Check freshness before relying on them.

Each five-minute poll handles up to 500 recent alerts, bounded paginated inventory of up to 10,000 visible agents, and a batch of up to 1,000 distinct endpoint/CVE pairs. Incomplete inventory scans retain prior state. Vulnerability scans resume until the end, then start a new scan; index changes during a scan may only appear on the following cycle. This is a local preview.

## Optional public CVE updates

Live does not permit public vulnerability or threat-intelligence feed jobs or manual CVE lookups. Keep `LIVE_FEEDS=false`. Use independently verified offline snapshots instead; see the local security preview below. Wazuh connectivity is configured separately.

## Other installation options

- [Desktop preview](../../desktop/README.md) for an existing hosted service. Package manager releases are pending.
- [Production deployment with Coolify](COOLIFY_DEPLOYMENT.md) for a shared server.

## Verify an installation

Every successful launcher start runs read-only checks before displaying the URL. Repeat them offline with `python3 start.py test --mode live` or `python3 start.py test --mode demo`. With both environments configured, `python3 start.py test` defaults to Live. The checks verify running services, Alembic migration heads, the UI bundle, API health, database, Valkey, object storage and anonymous access restrictions. A failure exits nonzero and leaves your volumes intact. Inspect `python3 start.py logs --mode live` or the equivalent Demo logs. There is no automatic rollback.

### Separate deployment pipeline

The **Post-deployment smoke tests** workflow runs on every branch push, version tags, pull requests to main and manual dispatch. A fresh GitHub-hosted Linux runner uses generated test credentials, temporary Docker volumes and simulated Wazuh responses. It does not connect to your computer or require secrets from your installation. The app and monitoring services remain self-hosted.

Check the job summary in GitHub Actions. Download the smoke artifact within three days for the HTML report and any browser failure diagnostics. A failing run returns a failed check. Branch protection and release gates are separate repository settings.

To reproduce the job on a fresh disposable checkout, run these commands from its root.

```sh
python3 -m pip install 'playwright>=1.50,<2'
python3 -m playwright install --with-deps chromium
python3 tests/deployment_smoke.py
```

The suite creates randomly named Compose projects and temporary credentials. It tests Demo login, then upgrades a separate Live project using the same temporary volumes. It uses the previous push or pull request base when compatible, otherwise the previous commit or a same-version rebuild. It checks authentication, imports, recovery, session invalidation, mocked Wazuh sync and browser navigation. It removes its test stacks and volumes on exit. Discard the entire runner after cancellation.

Open `smoke-results/index.html` for timings and results. Browser failures can include a screenshot, video and trace. Treat these as private because traces may include disposable session cookies. Use a fresh checkout for each run. Fast verification tests run with `python3 -m unittest discover -s tests -p 'test_deployment*.py' -v`.

### Live device and vulnerability freshness

Live Asset Inventory displays the last observed agent status separately from the last seen timestamp. After 30 minutes without a fresh monitoring observation, the displayed status is stale; a late older snapshot cannot overwrite a newer observation. The vulnerability poll pages distinct endpoint/CVE pairs, up to 1000 per run. If the bound is reached, the run is partial and the next scheduled poll resumes from the indexer continuation key. Findings and continuation are committed atomically; a failed poll does not advance the checkpoint. Completing the scan clears the checkpoint so the next cycle revisits earlier keys. Changing the configured indexer origin or reader resets the cursor. This is a rolling scan, not a point-in-time snapshot. Existing findings are never automatically closed due to absence from a partial or empty poll.

Live Asset Inventory now shows each monitoring source’s latest result, last successful poll and (for vulnerability sync) last scan completion. Polls overdue by 12 minutes are distinguished from device status. The selected asset shows up to 100 reported health changes (including the first observation following a gap over 30 minutes); no synthetic outage events are inferred. History starts on upgrade, and repeated or out-of-order observations are not recorded. The Add device guide offers copy buttons and prompts for a private file path in the endpoint terminal, never for key content in the browser.



### Managed Wazuh lifecycle and recovery (development preview)

On the Linux managed server, use `python3 -m deploy.local.wazuh revoke-agent --help` and `replace-agent --help` for a lost or retired endpoint. Supply its exact name and ID, a reason, and explicit `--apply`. Revocation invalidates its manager identity; replacement requires a distinct name and ID and a new private key. Historical AegisBridge records are retained. Do not reuse keys or publish them.

For same-version cold Wazuh recovery, stop Live and managed Wazuh and keep them stopped. Run `python3 -m deploy.local.wazuh_backup backup /private/backup-directory --apply`. Keep the printed catalog SHA-512 separately and use encrypted offline storage: the archive contains sensitive configuration, keys and telemetry. `verify DIRECTORY --sha512 DIGEST` checks the backup; `restore DIRECTORY --sha512 DIGEST --apply` requires a fresh target with the exact cached images and leaves services stopped. This is separate from the application workspace backup. Never restore over a working installation.

Live alert synchronization now resumes bounded oldest-first windows from durable PostgreSQL checkpoints; failed fetches and interrupted writes do not advance them. Overlap helps catch delayed events; this is not an immutable index snapshot, and retention or late events outside the overlap can still cause gaps. A partial scan is not a complete inventory.



### Local security review preview (Phases 4–6)

Live administrators can import authorized private-LAN neighbor observations and selected
Suricata EVE alert/flow/DNS metadata via `POST /api/v1/local/network/import`. Supply
`source` (neighbors or suricata), `sensor`, `interface`, `subnet`, `authorized: true`
and `content` (neighbor JSON or EVE JSONL). On Linux, run
`python3 -m deploy.local.passive_neighbors --help` for the existing neighbor-cache
exporter. No scanning or packet capture is performed. Observe only a network you
own or have permission to monitor. Discovered addresses are not enrolled agents;
network observations expire after 30 days. Review with `GET /api/v1/local/network/observations`.

Import NVD API 2.0 complete batches, CISA KEV catalogs, FIRST EPSS uncompressed daily
CSV, and OSV JSON through `POST /api/v1/local/intelligence/import` with `source`,
`sha256`, `source_date` and `content`. Obtain the expected digest and date from a
trusted independent source; calculating a hash of an untrusted download alone does
not establish authenticity. The API accepts up to 2 MB; for larger files (64 MiB)
and pinned ATT&CK STIX bundles, use the local API container with
`python -m app.local_intelligence --help` and pass the file on standard input.
Provenance and freshness are available at `GET /api/v1/local/intelligence/snapshots`.
OSV links are CVE alias references, not proof of package applicability.

Use `GET /api/v1/local/detections`, `POST /api/v1/local/detections/validate` and
`GET /api/v1/local/detections/review` for the experimental metadata review pack.
These rules classify existing sensor metadata, not independently detected attacks.
Explicit administrator review is supported by `POST /api/v1/local/alerts/{id}/triage`
and `POST /api/v1/local/vulnerabilities/{id}/ssvc`. All HTTP mutations require an
authenticated local administrator session and CSRF token. None deploys a rule,
suppresses alerts, executes commands, or remediates an endpoint automatically.
Physical network isolation, sensor installation, real-event acceptance and
production feed distribution remain separate gates.

### Local workflow development preview (Phase 7–10)

Live-only authenticated endpoints under `/api/v1/local/workflows` extend existing incident,
risk, governance, identity and dataset records. See the request models in `apps/api/app/api/v1/local_workflows.py` for exact request
bodies; interactive API documentation remains disabled in Live. Mutation endpoints require CSRF and the corresponding role permissions. Case exports
verify evidence bytes locally (maximum 32 MiB per object) and include a canonical metadata hash,
not a digital signature. Governance mappings are operator-declared references, not official
framework equivalence. Access review approvals never automatically grant privileges.

The console-only `app.local_account create-user` command receives JSON on stdin with
`email`, `name`, `password`, `role` (non-privileged initial role) and `new_key`
(64 hex characters). Use only from the trusted local Live API container; generate and securely
retain the recovery key offline. Never put secrets in command-line arguments or logs.

For reproducible, authorized local research, `python -m app.services.local_research --sha256 DIGEST --authorized`
reads numeric CSV from stdin; header `split,label,f1,...`, explicit train/test labels 0/1,
fixed-point features 0–1, distinct vectors. The API additionally records declared source,
revision and license metadata. Neither tool downloads data or sends predictions elsewhere.

### Local security assurance and release hardening (Phase 11–12 preview)

See [local security assurance](../security/LOCAL_ASSURANCE.md) for redacted
source review, deterministic lockfile SBOM, offline scanner report import and
ASVS-aligned assessment. See [offline operations](OFFLINE_OPERATIONS.md)
for independently pinned release signatures, authenticated cold backup
envelopes and physical offline acceptance. These are development/operator
previews; CI does not certify a production installer or use customer data.

### Existing 4.14.9 managed installations

The 4.14.12 pin selects fresh managed installations and endpoint kits. Existing 4.14.9 revision markers remain recognized for lifecycle and same-revision backup/restore; they are not silently migrated or considered patched. Do not install 4.14.12 agents against an older manager. Keep the original stack and media, make a cold backup and validate a separate upgrade candidate before switching. Older offline installation media must be regenerated for fresh installs.
