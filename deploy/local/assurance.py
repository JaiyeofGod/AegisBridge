"""Offline source assurance and reproducible lockfile SBOM. Never downloads or scans a network."""
import argparse
import ast
import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
MAX_SOURCE = 2 * 1024 * 1024
MAX_IMPORT = 32 * 1024 * 1024
LOCKS = ("apps/api/uv.lock", "pnpm-lock.yaml")
IMAGE_FILES = ("deploy/local/compose.yaml", "deploy/local/live.yaml",
               "apps/api/Dockerfile", "deploy/local/Dockerfile")
PACKAGE = re.compile(r"^[A-Za-z0-9._@/+~-]{1,200}$")
VERSION = re.compile(r"^[A-Za-z0-9._+~-]{1,100}$")
# Metadata only; never emit captured strings.
SECRET_RULES = {
    "github-token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{70,255})\b"),
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "private-key": re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----\s+[A-Za-z0-9+/=\r\n]{100,}-----END (?:[A-Z0-9]+ )?PRIVATE KEY-----"),
}
SOURCE_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".toml", ".yaml", ".yml", ".txt",
                   ".md", ".sh", ".ps1", ".conf", ".html", ".rs", ".ini", ".env", ".example"}
SEVERITIES = {"UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"}


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_bytes(root, relative, limit):
    path = root / relative
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Input must be a regular in-scope file.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input exceeds size bound.")
    return data


def node_packages(raw):
    """Strictly consume pnpm v9's packages key section (not peer snapshots)."""
    lines = raw.decode("utf-8").splitlines()
    if "lockfileVersion: '9.0'" not in lines or lines.count("packages:") != 1 or lines.count("snapshots:") != 1:
        raise ValueError("Unsupported pnpm lockfile layout.")
    start, end = lines.index("packages:"), lines.index("snapshots:")
    if end <= start:
        raise ValueError("Invalid pnpm packages section.")
    result = set()
    for line in lines[start + 1:end]:
        if not line.strip() or line.startswith("    "):
            continue
        match = re.fullmatch(r"  (?:'([^']+)'|([^:]+)):", line)
        if not match:
            raise ValueError("Unsupported pnpm package key.")
        name, sep, version = (match.group(1) or match.group(2)).rpartition("@")
        if not sep or not PACKAGE.fullmatch(name) or not VERSION.fullmatch(version):
            raise ValueError("Unsupported pnpm package identity.")
        result.add((name, version))
    if not result:
        raise ValueError("Empty pnpm dependency inventory.")
    return result


def components(root):
    result = {}
    hashes = {}
    for relative in LOCKS + IMAGE_FILES:
        raw = file_bytes(root, relative, MAX_SOURCE)
        hashes[relative] = sha(raw)
        if relative.endswith("uv.lock"):
            rows = tomllib.loads(raw.decode("utf-8"))["package"]
            pairs = {(r["name"], r["version"]) for r in rows if "registry" in r.get("source", {})}
            if not pairs:
                raise ValueError("Empty Python dependency inventory.")
            kind = "pypi"
        elif relative == "pnpm-lock.yaml":
            pairs = node_packages(raw)
            kind = "npm"
        else:
            for image in re.findall(r"(?im)^\s*(?:image:\s*|FROM\s+|COPY\s+--from=)([a-z0-9./_-]+(?::[a-z0-9._-]+)?(?:@sha256:[0-9a-f]{64})?)(?:\s|$)", raw.decode()):
                if ":" not in image or image.startswith("sha256:"):
                    continue
                ref = "image:" + image
                name, version = image.rsplit(":", 1)
                result[ref] = {"type": "container", "name": name, "version": version, "bom-ref": ref}
            continue
        for name, version in pairs:
            if not PACKAGE.fullmatch(name) or not VERSION.fullmatch(version):
                raise ValueError("Unsupported dependency identity.")
            ref = "pkg:" + kind + "/" + quote(name, safe="/") + "@" + quote(version, safe=".-_")
            result[ref] = {"type": "library", "name": name, "version": version, "purl": ref, "bom-ref": ref}
    # These are the pinned managed Wazuh image references used by offline media.
    from deploy.local.offline_wazuh import IMAGES as wazuh_images
    for image in wazuh_images:
        name, version = image.rsplit(":", 1)
        ref = "image:" + image
        result[ref] = {"type": "container", "name": name, "version": version, "bom-ref": ref}
    for relative in ("deploy/local/offline_wazuh.py", "deploy/local/wazuh.py"):
        hashes[relative] = sha(file_bytes(root, relative, MAX_SOURCE))
    return sorted(result.values(), key=lambda r: r["bom-ref"]), hashes


def sbom(root):
    items, hashes = components(root)
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "metadata": {"component": {"type": "application", "name": "AegisBridge"},
                         "properties": [{"name": "aegisbridge:scope", "value": "lockfile inventory including dev and platform variants; image references only, not runtime image contents"}]
                         + [{"name": "aegisbridge:sha256:" + p, "value": d} for p, d in sorted(hashes.items())]},
            "components": items}


def finding(kind, rule, location, severity, line=None, component=None, version=None):
    identity = [kind, rule, location, line, component, version]
    return {"id": sha(canonical(identity))[:24], "kind": kind, "rule": rule, "location": location,
            "line": line, "component": component, "version": version, "severity": severity}


def scan_text(path, source):
    rows = []
    for rule, pattern in SECRET_RULES.items():
        for match in pattern.finditer(source):
            rows.append(finding("secret-pattern", rule, path, "HIGH", source.count("\n", 0, match.start()) + 1))
    if path.endswith(".py") and (path.startswith(("apps/api/app/", "deploy/local/")) or path == "start.py"):
        tree = ast.parse(source, filename=path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            rule = None
            if name in ("eval", "exec"):
                rule = "dynamic-code-review"
            elif any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords):
                rule = "shell-execution-review"
            elif any(k.arg == "verify" and isinstance(k.value, ast.Constant) and k.value.value is False for k in node.keywords):
                rule = "tls-verification-review"
            if rule:
                rows.append(finding("static-review", rule, path, "MEDIUM", node.lineno))
    return rows


def scan(root):
    raw = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--cached"], timeout=30)
    findings, skipped = [], []
    count = 0
    for name in sorted(set(raw.decode("utf-8").split("\0")) - {""}):
        path = Path(name)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Invalid tracked path.")
        if path.suffix.lower() not in SOURCE_SUFFIXES and path.name not in ("Dockerfile", ".gitignore", ".npmrc"):
            continue
        try:
            data = file_bytes(root, name, MAX_SOURCE)
            if b"\0" in data:
                raise ValueError("binary")
            source = data.decode("utf-8")
        except (ValueError, UnicodeError, OSError):
            skipped.append(name)
            continue
        findings.extend(scan_text(name, source))
        count += 1
    return findings, {"text_files": count, "skipped_candidate_files": skipped}


def read_scan(path, expected, source):
    """Normalize an independently digest-pinned local Trivy JSON export.

    No scanner is invoked here. Raw matches, descriptions, URLs and paths are
    never persisted. The operator labels the covered filesystem/image scope.
    """
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or not PACKAGE.fullmatch(source):
        raise ValueError("Invalid scan digest or scope label.")
    raw = file_bytes(path.parent, path.name, MAX_IMPORT)
    if sha(raw) != expected:
        raise ValueError("Scan report digest mismatch.")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("SchemaVersion") != 2 or not isinstance(data.get("Results"), list) or not data["Results"]:
        raise ValueError("Unsupported or empty Trivy results.")
    rows = []
    for result in data["Results"]:
        if not isinstance(result, dict):
            raise ValueError("Invalid result.")
        vulns = result.get("Vulnerabilities") or []
        if not isinstance(vulns, list):
            raise ValueError("Invalid vulnerability list.")
        for row in vulns:
            if not isinstance(row, dict):
                raise ValueError("Invalid vulnerability record.")
            rule, name, version = row.get("VulnerabilityID"), row.get("PkgName"), row.get("InstalledVersion")
            severity = row.get("Severity", "UNKNOWN")
            if not all(isinstance(x, str) for x in (rule, name, version, severity)) or not (
                PACKAGE.fullmatch(rule) and PACKAGE.fullmatch(name) and re.fullmatch(r"[A-Za-z0-9._+~:-]{1,100}", version) and severity in SEVERITIES
            ):
                raise ValueError("Unsupported scanner vulnerability identity.")
            rows.append(finding("imported-vulnerability", rule, source, severity, component=name, version=version))
            if len(rows) > 100_000:
                raise ValueError("Too many findings.")
    return rows, {"scope": source, "sha256": expected, "result_sections": len(data["Results"]),
                  "limitations": "operator-supplied scanner export; freshness and completeness not independently established"}


def reconcile(rows, old=None):
    """Preserve manual dispositions by exact finding identity; never auto-close."""
    current = {r["id"]: dict(r, observation="observed", disposition="open", note="") for r in rows}
    if old is not None:
        if not isinstance(old, dict) or old.get("format") != 1 or not isinstance(old.get("findings"), list):
            raise ValueError("Invalid previous assurance report.")
        for prior in old["findings"]:
            if not isinstance(prior, dict) or prior.get("disposition") not in ("open", "in_review", "accepted", "remediated") or not isinstance(prior.get("note"), str) or len(prior["note"]) > 2000:
                raise ValueError("Invalid remediation disposition.")
            key = prior.get("id")
            if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{24}", key):
                raise ValueError("Invalid finding identity.")
            if key in current:
                current[key].update(disposition=prior["disposition"], note=prior["note"])
            else:
                # Omit untrusted extra fields; absence is not remediation.
                current[key] = {k: prior.get(k) for k in ("id", "kind", "rule", "location", "line", "component", "version", "severity", "disposition", "note")}
                current[key]["observation"] = "not_observed"
    return sorted(current.values(), key=lambda r: r["id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New private report directory outside checkout.")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--trivy", nargs=3, action="append", metavar=("JSON", "SHA256", "SCOPE"), default=[])
    args = parser.parse_args()
    try:
        out = args.output.resolve()
        if out.is_relative_to(ROOT.resolve()) or out.exists() or args.output.is_symlink():
            raise ValueError("Choose a new report directory outside checkout.")
        inventory = sbom(ROOT)
        rows, coverage = scan(ROOT)
        imports = []
        for filename, digest, scope in args.trivy:
            imported, source = read_scan(Path(filename), digest, scope)
            rows.extend(imported)
            imports.append(source)
        old = json.loads(file_bytes(args.previous.parent, args.previous.name, MAX_IMPORT)) if args.previous else None
        report = {"format": 1, "source_scan": coverage, "scanner_imports": imports,
                  "vulnerability_scan": "imported_not_independently_verified" if imports else "not_run",
                  "findings": reconcile(rows, old)}
        out.mkdir(mode=0o700)
        for name, value in (("sbom.cdx.json", inventory), ("assurance.json", report)):
            with (out / name).open("xb") as stream:
                stream.write(canonical(value))
        secret_count = sum(r["kind"] == "secret-pattern" for r in rows)
        print(f"Inventory components: {len(inventory['components'])}; source files: {coverage['text_files']}; findings: {len(rows)}; secret patterns: {secret_count}")
        print("Reports are private local artifacts. Findings need analyst review; no security certification.")
        return 1 if secret_count or coverage["skipped_candidate_files"] else 0
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, subprocess.SubprocessError):
        parser.exit(2, "Assurance failed: invalid input, unsupported lockfile, source syntax, or filesystem error. No clean result claimed.\n")


if __name__ == "__main__":
    raise SystemExit(main())
