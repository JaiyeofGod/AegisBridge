# Local closeout: workflow and release verification

## Local Live workflow UI
Use **Local workflows** in the sidebar of Live. Each category exposes fixed,
permission-scoped operations. Record IDs refer to existing local inventory records;
use the existing domain pages to inspect records and perform task/policy updates.
Results and exports remain local. Import only files obtained independently and
authorized for the workspace. Digest fields must come from a separate trusted source.
No operation invokes a remote endpoint command or grants a role merely on approval.
The separate grant action adds the approved role, invalidates the target account's
sessions and records the grant transaction. An independent administrator must
review their own access via a different user.

## Run approved offline vulnerability scans
Obtain a verified compatible Trivy container image and vulnerability database
on a separate authorized acquisition host. Verify their origin, freshness,
license and independent hashes; transfer to a disposable local development
computer. Load the scanner image into the local Docker engine and determine
its independently trusted immutable image ID. Do not use installed customer
workspaces or raw telemetry as input. Use an export of tracked source
(e.g. git archive extracted to a private temporary directory) or an independently
verified development image archive. Then run:

```sh
python3 -m deploy.local.offline_scan --scanner-image-id sha256:IMAGE_ID --kind fs \
  --source /private/source-export --db /private/trivy-db/db \
  --db-sha256 DB_HASH --metadata-sha256 METADATA_HASH --output /private/fs-scan.json
```

Use kind image and the saved container image tar to scan installed-image contents.
The command does not acquire images or databases and rejects remote Docker
contexts. It disables container networking, uses an immutable scanner ID and
read-only input, copies the independently hashed DB into temporary cache, then
writes only a new output file. The scanner is trusted software: validate its
publisher independently, monitor resource usage and review raw results locally.
Use the returned SHA-256 with the existing assurance importer. This is not a
full ASVS assessment, scanner freshness guarantee or a clean bill of health.

## Signed release selection
For signed release media, choose **Use release media**, choose a separately
trusted publisher public key and enter its independent SHA-256 key fingerprint.
The wizard verifies the signature and all catalog-bound package bytes. OpenSSL
with Ed25519 support must already be available. Unsigned preview media continues
to require an independently trusted SHA-512. It is not a production signed
release. A production bootstrap must eventually enforce a publisher trust anchor
even if a signature file is removed.

For automated preflight of signed media:
```sh
python3 setup_gui.py --release /private/release --release-public-key /private/publisher.pem --release-fingerprint TRUSTED_SHA256 --release-check
```

## Physical acceptance: still required
- Fresh native install and recovery on Windows, Linux and supported Intel/ARM Macs.
- Complete pre-acquired OS/runtime/vendor dependency media with no WAN access.
- Authorized endpoint enrollment, disconnect/reconnect, revocation and replacement.
- Real Wazuh alert attribution, sensor data, CVE and offline restart recovery.
- Backup, restore, rollback and uninstall retaining data.
- Native publisher signing/notarization and final release approval.

Keep all owner accounts, keys, findings and telemetry off GitHub Actions.
