"""Create a new digest-bound assurance disposition report without rewriting evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from deploy.local import assurance


def review(source, expected, output, finding_id, disposition, note):
    if not re.fullmatch(r"[a-f0-9]{64}", expected) or not re.fullmatch(r"[a-f0-9]{24}", finding_id):
        raise ValueError("Invalid independent digest or finding identity.")
    if disposition not in {"in_review", "accepted", "remediated", "open"} or not 3 <= len(note.strip()) <= 2000:
        raise ValueError("Explicit review disposition and note required.")
    raw = assurance.file_bytes(source.parent, source.name, assurance.MAX_IMPORT)
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Report digest mismatch.")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("findings"), list):
        raise ValueError("Invalid assurance report.")
    found = [row for row in data["findings"] if isinstance(row, dict) and row.get("id") == finding_id]
    if len(found) != 1:
        raise ValueError("Finding missing or duplicated.")
    if disposition == "remediated" and found[0].get("observation") == "observed":
        raise ValueError("Present finding cannot be marked remediated; verify a new scan first.")
    found[0]["disposition"], found[0]["note"] = disposition, note.strip()
    # Original stays intact; bind the new report to previous evidence.
    data["previous_report_sha256"] = expected
    result = assurance.canonical(data)
    with output.open("xb") as stream:
        stream.write(result)
    return hashlib.sha256(result).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--finding-id", required=True)
    p.add_argument("--disposition", choices=["in_review", "accepted", "remediated", "open"], required=True)
    p.add_argument("--note", required=True)
    args = p.parse_args()
    try:
        print("New reviewed report SHA-256:", review(args.source, args.sha256, args.output, args.finding_id, args.disposition, args.note))
    except (ValueError, KeyError, TypeError, OSError):
        p.exit(1, "Review rejected; source report unchanged.\n")


if __name__ == "__main__":
    main()
