# Local security integration closeout (development preview)

MFA is explicitly excluded from this increment by the owner. Existing password
authentication, role governance, session revocation and recovery remain in scope.
All operations remain local and require authorized source data.

## Authorization

Live now fails closed when an authenticated principal's database contains more
than one organization, or the single organization is not the principal's
operator workspace. The architecture is single-workspace per Live instance,
not a multi-tenant service. Do not override this check to use a mixed restoration.
The disposable API smoke enumerates its registered v1 routes and checks anonymous
denial and missing CSRF rejection on protected mutations. Public health and
session/login/logout routes have separate tests. This is not full object-level
authorization proof or an ASVS certification.

## Local sensor and router metadata

Read a pre-existing IPv4 dnsmasq lease snapshot (for a compatible router or
gateway), or export an existing Suricata EVE JSONL file. Neither command
configures the router, listens on the network or probes other hosts.

```sh
python3 -m deploy.local.passive_router --kind dhcp --source /private/dnsmasq.leases --subnet 192.168.9.0/24 --output /private/leases.json --authorized
python3 -m deploy.local.passive_router --kind suricata --source /private/eve.json --subnet 192.168.9.0/24 --output /private/sensor.jsonl --authorized
```

Import the result under Local workflows > Network monitoring, selecting the
corresponding source and exact authorized subnet. DHCP records are lease
observations, not liveness or device identity. DNS response codes are optional;
names, payloads, MAC addresses and host/client names are excluded. Review the
24-hour summary and existing 30-day retention. Physical sensor deployment,
vendor-specific API support, continuous collection and real DNS/flow detection
acceptance still require supported hardware and approved source configuration.

## Sigma

Use an independently acquired and verified pySigma release with its matcher
API (`sigma.matching.Event`, `EventLogSource`, `SigmaMatcher`), in a disposable
local environment with no external network. No runtime dependency installer or
package download is triggered. Supply a licensed YAML collection with unique
rule UUIDs, and up to 1,000 ordered, normalized JSON records with explicit
logsource, timestamp (timezone required) and data. Field mappings must match the
rule; the engine rejects unsupported operations rather than silently ignoring
them. Review counts, not raw logs, are exported:

```sh
python3 -m deploy.local.sigma_review --rules /private/rules.yml --rules-sha256 RULE_SHA256 --events /private/events.json --events-sha256 EVENT_SHA256 --output /private/sigma-review.json --authorized
```

Import under Detection and SOC > Import verified Sigma review. A report digest
binds the bytes, but is not proof of source truth, false-positive performance
or active detection deployment. The catalog records separate version and
review evidence; no Wazuh rules or automatic response are deployed. pySigma
adapter fixtures use a fake matcher in CI where the independent wheelhouse is
not present. Real matching, supported field mapping, coverage and sensor
deployment remain acceptance gates. See official pySigma matching docs:
https://sigmahq-pysigma.readthedocs.io/en/stable/guides/matching.html

## Vendor risk and framework catalog

Use Local workflows > Vendor risk to register a vendor and service, record an
assessment and finding, and review history. Approval requires risk acceptance
permission; high/critical findings prevent an approved outcome. These are
manual decisions and not external vendor certifications. Import framework
references using a separately verified, authorized JSON array of objects
with exact fields `code`, `title`, `family` (string or null). The three supported
framework versions remain CSF 2.0, CIS 8.1 and SP 800-53 Rev 5; repeated
identical imports preserve records and conflicting controls are rejected.
No copyrighted framework content is redistributed or official equivalence claimed.

## Scanner and remediation

Use approved cached scanner/database bytes, see LOCAL_CLOSEOUT.md.
For an image archive, additionally obtain the independent archive SHA-256 and
choose JSON vulnerability results or CycloneDX image component inventory:

```sh
python3 -m deploy.local.offline_scan --scanner-image-id sha256:IMAGE_ID --kind image --source /private/image.tar --image-sha256 ARCHIVE_HASH --db /private/trivy-db/db --db-sha256 DB_HASH --metadata-sha256 META_HASH --format cyclonedx --output /private/image-sbom.json
```

Run again with `--format json` and a different output for vulnerability
findings. The hash is checked before and after scanning; no image pull or
network is permitted. Trivy SBOM output is not a complete source dependency
or exploitability guarantee. Actual scanner image/DB evidence remains open.
Use the existing assurance importer, then explicitly record a finding
disposition into a new local report (never overwrite the previous report):

```sh
python3 -m deploy.local.assurance_review --source /private/assurance.json --sha256 REPORT_HASH --output /private/reviewed.json --finding-id FINDING_ID --disposition in_review --note "Reviewed installed version and update plan"
```

A currently observed finding cannot be marked remediated; use a fresh scan
and verify coverage first. No package patching or acceptance is automatic.

## Offline runtime and release

Use a separately authenticated runtime.json catalog, with a SHA-512 for
each package, and verified vendor files. Copy only exact catalog bytes:

```sh
python3 -m deploy.local.runtime_media --source /private/vendor-packages --catalog /private/runtime.json --sha512 TRUSTED_CATALOG_HASH --output /private/runtime-bundle --target linux/amd64
```

Linux install performs target-side read-only APT simulation against verified
local DEBs before dpkg. A missing package/version or removal blocks it. Windows
allows a separately authenticated optional `wsl.msi`; it uses the vendor's
interactive installation, not silent OS changes or online WSL acquisition.
OS features, hardware virtualization, reboot, vendor license/elevation and
complete dependency closure on the actual target are required. Mac/Windows
vendor installers must still be obtained and signed by their own publishers.

For a production media preflight, explicitly require signed media:
```sh
python3 setup_gui.py --release /private/release --release-public-key /private/publisher.pem --release-fingerprint TRUSTED_KEY_HASH --release-check --require-signature
```

Digest-only unsigned preview media now verifies every catalog-bound byte and
rejects extras. This preflight is not a production-native publisher trust
anchor; platform signing/notarization, complete vendor media availability,
runtime testing and physical offline acceptance remain required.

