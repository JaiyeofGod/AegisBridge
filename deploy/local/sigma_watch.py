"""Scheduled digest-pinned Sigma evaluation of authorized bounded metadata exports."""
from importlib.metadata import version
import json
from urllib.error import HTTPError

from deploy.local import network_watch as watch, sigma_review


def poll(rule_path, rule_hash, source, path, binding, request):
    from sigma.collection import SigmaCollection
    from sigma.matching import Event, EventLogSource, SigmaMatcher
    rules = sigma_review.verified(rule_path, rule_hash, 250_000)
    cursor = watch.load_state(path, binding)
    try:
        export = request("/local/detections/events/export", {"source": source, "authorized": True})
    except HTTPError as error:
        if error.code == 409:
            print("No evaluable event export; no detection result claimed.", flush=True)
            return None
        raise
    content = export["content"]
    raw = content.encode()
    event_hash = watch.digest(raw)
    if (export["format"] != "sigma-events-v1" or export["source"] != source or export["sha256"] != event_hash or len(raw) > 2_000_000
            or export["truncated"] is not False):
        raise ValueError("Unverified or incomplete export.")
    if cursor and cursor["digest"] == event_hash:
        return None
    result = sigma_review.evaluate(rules, content, collection_cls=SigmaCollection, event_cls=Event,
                                   source_cls=EventLogSource, matcher_cls=SigmaMatcher)
    if result["event_count"] != export["event_count"]:
        raise ValueError("Export count mismatch.")
    result.update(format="sigma-review-v1", rules_sha256=rule_hash, events_sha256=event_hash,
                  engine_version=version("pysigma"))
    report = json.dumps(result, sort_keys=True) + "\n"
    ack = request("/local/workflows/sigma/reviews", {"sha256": watch.digest(report.encode()),
                                                       "content": report, "authorized": True})
    if (not isinstance(ack, dict) or type(ack.get("added")) is not int or not 0 <= ack["added"] <= len(result["rules"])
            or ack.get("sha256") != watch.digest(report.encode()) or ack.get("rules") != len(result["rules"])):
        raise ValueError("Report acknowledgement invalid.")
    watch.save_state(path, binding, {"digest": event_hash})
    print("Sigma metadata window review accepted.", flush=True)
    return result
