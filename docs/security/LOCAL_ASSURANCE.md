# Local security and release assurance

This is a developer/operator workflow, not a second SIEM or a live scanner.
Use a trusted checkout on a disposable development host; no customer data,
installed workspace files, recovery keys or private telemetry enter CI.

## Offline checks

After installing the pinned development dependencies from a trusted cache:
```sh
python3 -m unittest discover -s tests -p 'test_deployment*.py' -v
python3 -m deploy.local.assurance --output /private/new-assurance-directory
pnpm --filter @aegisbridge/web typecheck
pnpm --filter @aegisbridge/web lint
pnpm --filter @aegisbridge/web test
cd apps/api
uv run --no-sync ruff check --select F821,F823 app
```
The source tool needs Python 3.14 for the application grammar and Git. It
reads tracked text files only, never prints matched secret values, and fails
on unscannable candidate files or high-confidence secret patterns. The
limited AST review flags dynamic code, shell execution and disabled TLS
verification for human review, not automatic vulnerability verdicts.

The generated CycloneDX 1.6 inventory includes Python and npm lockfile
components (including development and platform variants), Docker base and
managed Wazuh image references. It is not an installed-image component
inventory, a transitive dependency graph or a clean vulnerability scan.

### Offline vulnerability scans

Use a separately verified, locally installed Trivy executable with a
pre-acquired database cache on a WAN-denied development host. Do not install
or fetch anything as part of application runtime. For example (adapt the
cache directory and explicitly selected local image):
```sh
trivy fs --cache-dir /private/trivy-cache --skip-db-update --skip-java-db-update --skip-check-update --offline-scan --scanners vuln --format json --output /private/fs.json .
trivy image --cache-dir /private/trivy-cache --skip-db-update --skip-java-db-update --skip-check-update --offline-scan --image-src docker --scanners vuln --format json --output /private/image.json aegisbridge-live-api:latest
```
Run only against authorized code and locally present images. Confirm the
scanner version, database freshness, complete results and independent hashes.
Never upload scan data. The report importer accepts a supplied SHA-256 and
scope, e.g. `--trivy /private/fs.json HASH source`; repeat for each scope.
It retains only vulnerability ID, package, version, severity and scope, not
raw matches, descriptions or paths. A previous private assurance report can
be passed via `--previous` to preserve reviewed dispositions; absence is
marked not observed, never automatically resolved. Edit disposition (open,
in_review, accepted, remediated) and rationale only in private reports.
A missing scanner report is explicitly not run; this is not a guarantee of
complete or current coverage. Imported scanner findings need independent
validation and remediation.

## Meaningful ASVS-aligned assessment subset

| Area | Automated evidence | Remaining gap |
|---|---|---|
| Authentication and session | Login/CSRF/recovery/revocation integration; account cache headers | MFA, independent session design review |
| Authorization and object access | Unauthenticated access, role denial, evidence linkage tests | Comprehensive legacy route and cross-organization coverage |
| Data protection | Private evidence, digest checking, encrypted backup envelope fixtures | Key custody, real-device restore and retention verification |
| Configuration | Live production guards, loopback binding and actual internal backend network inspection | Independent LAN/host firewall and WAN-denied OS acceptance |
| Web controls | Frame isolation, same-origin CSP, untrusted origin preflight, keyboard navigation | Full CSP hardening and comprehensive accessibility/DAST |
| Software supply chain | Locked dependency inventory, action commit pins for new assurance workflow, signed release tamper fixtures | Actual image-layer SBOM, vendor signature chain, complete scanner coverage |

This is a project-specific assessment subset, not an ASVS certification or
official requirement-by-requirement crosswalk. Record manual findings, owner,
evidence and retest before declaring a control satisfied. CI tests only
disposable data; real-device acceptance remains local.

## Secure release gate

Require exact commit push and PR smoke checks, security workflow and packaging
jobs. Review source/scan findings separately; CI green is not production
approval. Independently validate the signed release on the actual supported
host before publication. See
[offline operations](../deployment/OFFLINE_OPERATIONS.md).
