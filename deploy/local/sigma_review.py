"""Evaluate digest-pinned Sigma YAML with an independently installed pySigma matcher.
Inputs are authorized normalized local events; output contains counts, not raw logs.
"""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import warnings

MAX_RULES = 100
MAX_EVENTS = 1000


def verified(path, expected, limit):
    if (not re.fullmatch(r"[a-f0-9]{64}", expected) or path.is_symlink()
            or not path.is_file() or path.stat().st_size > limit):
        raise ValueError("Invalid verified input.")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Input digest mismatch.")
    return raw.decode("utf-8")


def evaluate(rules, events, *, collection_cls, event_cls, source_cls, matcher_cls):
    collection = collection_cls.from_yaml(rules)
    if not 1 <= len(collection.rules) <= MAX_RULES:
        raise ValueError("Rule count outside supported bounds.")
    identities = {}
    for rule in collection.rules:
        identity = str(rule.id)
        if not re.fullmatch(r"[a-f0-9-]{36}", identity) or identity in identities:
            raise ValueError("Every rule must have a unique UUID.")
        identities[identity] = rule
    records = json.loads(events)
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_EVENTS:
        raise ValueError("Event count outside supported bounds.")
    counts = Counter()
    last = None
    # No plugin/pipeline installation or arbitrary Python processing. The engine
    # handles its supported selections, modifiers, filters and correlations.
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with matcher_cls(collection, collect_errors=False, max_correlation_groups=MAX_EVENTS,
                         max_correlation_state=MAX_EVENTS) as matcher:
            for row in records:
                if not isinstance(row, dict) or set(row) != {"timestamp", "logsource", "data"}:
                    raise ValueError("Unexpected event fields.")
                ts = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
                if ts.tzinfo is None or (last is not None and ts < last):
                    raise ValueError("Time zone and ascending timestamps required.")
                last = ts
                source = row["logsource"]
                if (not isinstance(source, dict) or not source or set(source) - {"category", "product", "service"}
                        or any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", v) for v in source.values())
                        or not isinstance(row["data"], dict)):
                    raise ValueError("Invalid normalized log source.")
                for match in matcher.match(event_cls(timestamp=ts, logsource=source_cls(**source), data=row["data"])):
                    identity = str(match.rule.id)
                    if identity not in identities:
                        raise ValueError("Unrecognized rule result.")
                    counts[identity] += 1
                    if counts[identity] > 100_000:
                        raise ValueError("Match count exceeded.")
            if matcher.errors:
                raise ValueError("Sigma engine reported errors.")
    return {"event_count": len(records), "rules": [{"id": identity, "matches": counts[identity]} for identity in sorted(identities)]}


def run(rule_path, rule_digest, event_path, event_digest, output):
    from sigma.collection import SigmaCollection
    from sigma.matching import Event, EventLogSource, SigmaMatcher
    rules = verified(rule_path, rule_digest, 250_000)
    events = verified(event_path, event_digest, 2_000_000)
    result = evaluate(rules, events, collection_cls=SigmaCollection, event_cls=Event,
                      source_cls=EventLogSource, matcher_cls=SigmaMatcher)
    result.update(format="sigma-review-v1", rules_sha256=rule_digest, events_sha256=event_digest,
                  engine_version=version("pysigma"))
    raw = (json.dumps(result, sort_keys=True) + "\n").encode()
    with output.open("xb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("rules", "events"):
        p.add_argument("--"+key, type=Path, required=True)
        p.add_argument("--"+key+"-sha256", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--authorized", action="store_true")
    args = p.parse_args()
    if not args.authorized:
        p.exit(1, "Authorized local event export required.\n")
    try:
        print("Sigma review SHA-256:", run(args.rules, args.rules_sha256, args.events, args.events_sha256, args.output))
    except Exception:
        # Engine errors might include raw event fields; never echo them.
        p.exit(1, "Sigma review failed; do not treat it as zero matches. Check verified engine and input.\n")


if __name__ == "__main__":
    main()
