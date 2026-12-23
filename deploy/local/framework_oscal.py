"""Convert verified OSCAL catalog references into bounded local import batches.

Only IDs, titles and family identifiers are exported; no control prose, links,
parameters, evidence, or claims of framework equivalence are copied.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import os


def extract(raw):
    data = json.loads(raw)
    catalog = data["catalog"]
    metadata = catalog["metadata"]
    title = metadata["title"]
    version = metadata["version"]
    if not isinstance(title, str) or "800-53" not in title or not isinstance(version, str) or not re.fullmatch(r"5(?:\.\d+){0,2}", version):
        raise ValueError("Expected a revision 5 catalog.")
    rows = []
    seen = set()

    def walk(node, family=None, depth=0):
        if depth > 12:
            raise ValueError("Unexpected catalog nesting.")
        for group in node.get("groups", []):
            code = group["id"]
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9()._-]{1,32}", code):
                raise ValueError("Invalid group identifier.")
            walk(group, code.upper(), depth+1)
        for control in node.get("controls", []):
            code, label = control["id"], control["title"]
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9()._-]{1,32}", code):
                raise ValueError("Invalid reference identifier.")
            code = code.upper()
            # OSCAL IDs often use ac-2.1; preserve the exact structural identity
            # while making case consistent with the existing operator references.
            if code in seen or not isinstance(label, str) or not label.strip() or len(label) > 200 or any(ord(c)<32 for c in label):
                raise ValueError("Invalid or conflicting reference.")
            seen.add(code)
            rows.append({"code": code, "title": label.strip(), "family": family})
            if len(rows) > 5000:
                raise ValueError("Catalog exceeds reference limit.")
            walk(control, family, depth+1)

    walk(catalog)
    if not rows:
        raise ValueError("No control references.")
    return sorted(rows, key=lambda row: row["code"]), version


def convert(source, expected, output):
    if not re.fullmatch(r"[a-f0-9]{64}", expected) or source.is_symlink() or not source.is_file():
        raise ValueError("Verified regular catalog required.")
    with source.open("rb") as stream:
        raw = stream.read(30_000_001)
    if len(raw) > 30_000_000 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Catalog digest mismatch.")
    rows, version = extract(raw)
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a new output directory.")
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        stage = Path(temporary)/"batch"
        stage.mkdir(mode=0o700)
        files = []
        for i in range(0, len(rows), 500):
            name = f"references-{i//500+1:03}.json"
            encoded = json.dumps(rows[i:i+500], sort_keys=True, ensure_ascii=False).encode()
            (stage/name).write_bytes(encoded)
            files.append({"file":name,"sha256":hashlib.sha256(encoded).hexdigest(),"count":len(rows[i:i+500])})
        manifest = {"format":1,"framework":"NIST-800-53","source_sha256":expected,
                    "catalog_version":version,"reference_count":len(rows),"files":files}
        (stage/"manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
        os.rename(stage, output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    if not args.authorized:
        parser.exit(1, "Explicit catalog authorization required.\n")
    try:
        print("Converted references:", convert(args.source,args.sha256,args.output)["reference_count"])
    except (ValueError, OSError, KeyError, TypeError, RecursionError):
        parser.exit(1, "Catalog conversion failed; verify format and digest.\n")


if __name__ == "__main__":
    main()
