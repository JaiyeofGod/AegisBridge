# Foreground continuous metadata and offline Sigma review

This increment introduces a local foreground collector, not a router
management service or a background system agent. Requires Linux, an existing
approved sensor export and access to an already-running private Live instance.
No capture, active probes, external HTTP, router configuration changes or
automatic firewall actions are performed. IPv4 DHCP uses the existing dnsmasq
lease file format; Suricata supports EVE alert/flow/DNS records.

## Collector

Create a private state directory in your own home directory, one per source.
Read permission on the existing source is required; do not grant the collector
root access or widen the sensor file's permissions unnecessarily.

```sh
python3 -m deploy.local.network_watch --kind suricata --source /path/to/eve.json --subnet 10.10.10.0/24 --sensor lab-suricata --interface eth1 --state "$HOME/.aegis-suricata" --start-at-end --authorized
```

Use your Live administrator credentials at the prompt. Credentials and session
cookies stay in process memory. The HTTP client connects only to 127.0.0.1
(default port 8788), disables proxies and redirects, and uses the existing
session and CSRF controls. Stop with Ctrl-C; there is no background persistence.
Use `--once` to process one batch, and `--interval` (5–3600 seconds) to choose
the poll interval. Without `--start-at-end`, initial collection starts from
the beginning; records older than retention fail validation rather than silently
claim completeness. The initial tail option skips prior records by explicit
choice and records position before forwarding new events.

A private checkpoint stores a hashed binding, file identity, byte offset and
short content-anchor digest. It advances only after a valid server response
(or when a complete batch contains no supported/scope-matching records).
Partial final lines are not consumed. Retries use server-side deduplication.
Rotation, truncation, rewrite, malformed records, expired sessions and outages
stop the process; no silent reset. Inspect/drain the old file with its existing
checkpoint where possible, then choose a new state directory for the new file.
A rotation gap is not represented as coverage. Copy-truncate with identical
anchor bytes cannot be perfectly detected; use rename-style rotation and
supervise the foreground process. This is not a lossless event broker.

For a dnsmasq lease export, use `--kind dhcp` with a separate private state and
IPv4 subnet, without `--start-at-end`. Unchanged snapshots are not reimported;
the source modification time is the observation timestamp. Expired leases
are ignored. Refresh the export if stale. Lease observations are not proofs of
device liveness. No MAC addresses, hostnames, public peers or raw logs are sent.

## Real pySigma review

Local security workflows > Detection and SOC > Export selected Sigma events:
choose Wazuh or Suricata and authorize the export. The response includes a
digest, sample count, 24-hour window and truncation indicator. Save exact
JSON bytes using the result button, then use the displayed SHA-256 in the
existing `deploy.local.sigma_review` command (see SECURITY_CLOSEOUT_2.md).
A matching digest establishes byte identity, not independent source truth.

Supported local logsource products are `wazuh` and `suricata`. Wazuh exposes
selected rule ID, rule level and ATT&CK technique IDs. Suricata exposes kind,
protocol, rule ID, level, and packet/byte counts if present. No IP addresses,
accounts, descriptions or raw events are exported. Rules must target these
explicit normalized fields; Windows/Linux raw-event rules are not
automatically translated. Full source coverage, alert generation/deployment,
continuous Sigma matching, and independent performance validation remain open.

A separate GitHub CI job installs pinned pySigma 2.5.0 with binary dependencies
from public package infrastructure, then tests real matching on synthetic
records. It does not send real logs or install the engine on Live. A complete
hash-locked offline wheelhouse and physical install remain separate gates.

## NIST OSCAL catalog reference conversion

Acquire the applicable official revision 5 OSCAL JSON catalog independently
from NIST's oscal-content repository; verify its digest from your trusted
acquisition process. No catalog content is bundled with this code.

```sh
python3 -m deploy.local.framework_oscal --source /private/catalog.json --sha256 TRUSTED_HASH --output /private/nist-references --authorized
```

Import each manifest-listed batch (up to 500 references) through Local
security workflows > Governance and risk, select NIST-800-53 and use the
batch's digest. The converter retains only uppercase structural OSCAL IDs,
titles and group IDs. It does not copy prose, parameters or evidence, normalize
enhancements into alternate control ID conventions, claim official equivalence,
or change prior imported records. The source digest and specific catalog
version remain in the private manifest, not a versioned upstream database
registry. Conflicting existing records must be reviewed, not overwritten.
