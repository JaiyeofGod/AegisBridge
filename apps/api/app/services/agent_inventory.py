"""Bounded, read-only enumeration of visible Wazuh endpoint identities.

A full poll commits only after its complete enumeration passes validation. A
bounded connection probe may report more rows, but cannot write observations.
"""
from datetime import datetime, timedelta
import re
import time

from app.services.local_reports import HOST

AGENT_LIMIT = 10_000
PAGE_SIZE = 250
PAGE_BUDGET = 128
SCAN_SECONDS = 120
AGENT_ID = re.compile(r"[0-9]{3,16}")


class AgentInventoryError(ValueError):
    """Sanitized inventory validation error; never include source data."""


def identity(value, *, manager=False):
    if not isinstance(value, str) or not AGENT_ID.fullmatch(value) or (value == "000" and not manager):
        raise AgentInventoryError("Invalid agent identity")
    return value


def remember(row, ids, names, *, manager=False):
    if not isinstance(row, dict):
        raise AgentInventoryError("Malformed agent row")
    key = identity(row.get("id"), manager=manager)
    if key in ids:
        raise AgentInventoryError("Duplicate agent identity; inventory retained")
    ids.add(key)
    if key == "000":  # Manager is never an endpoint asset.
        return
    name = row.get("name")
    if not isinstance(name, str) or not HOST.fullmatch(name):
        raise AgentInventoryError("Invalid agent name")
    name = name.lower()
    if name in names:
        raise AgentInventoryError("Conflicting agent names; inventory retained")
    names.add(name)
    # Unknown vendor status text is mapped to unknown by update_agent_health.
    if not isinstance(row.get("status"), str) or (row.get("os") is not None and not isinstance(row["os"], dict)):
        raise AgentInventoryError("Malformed agent health fields")


def parameters(limit):
    if type(limit) is not int or not 1 <= limit <= AGENT_LIMIT:
        raise AgentInventoryError("Invalid agent inventory limit")


def monitoring_pages(request, *, limit, moment):
    """Read composite pages using the indexer's opaque after_key.

    The callback receives a fixed lookback interval, not a moving now query.
    The extra row distinguishes an exact-limit result from incomplete results.
    """
    parameters(limit)
    rows, ids, names = [], set(), set()
    after = None
    lower = moment - timedelta(minutes=30)
    deadline = time.monotonic() + SCAN_SECONDS
    for _ in range(PAGE_BUDGET):
        if time.monotonic() >= deadline:
            raise AgentInventoryError("Agent inventory scan timed out; inventory retained")
        size = min(PAGE_SIZE, limit + 1 - len(rows))
        composite = {"size": size, "sources": [{"id": {"terms": {"field": "id"}}}]}
        if after is not None:
            composite["after"] = after
        result = request(composite, lower, moment)
        if time.monotonic() >= deadline:
            raise AgentInventoryError("Agent inventory scan timed out; inventory retained")
        if not isinstance(result, dict):
            raise AgentInventoryError("Malformed monitoring response")
        buckets = result.get("buckets")
        if not isinstance(buckets, list) or len(buckets) > size:
            raise AgentInventoryError("Unexpected agent buckets")
        previous = after["id"] if after is not None else None
        for bucket in buckets:
            key = identity(bucket["key"]["id"])
            if previous is not None and key <= previous:
                raise AgentInventoryError("Non-advancing agent page; inventory retained")
            previous = key
            if len(rows) == limit:
                return rows, True
            hits = bucket["latest"]["hits"]["hits"]
            if not isinstance(hits, list) or len(hits) != 1:
                raise AgentInventoryError("Missing latest monitoring snapshot")
            row = hits[0]["_source"]
            if not isinstance(row, dict) or row.get("id") != key:
                raise AgentInventoryError("Mismatched monitoring agent identity")
            remember(row, ids, names)
            stamp = datetime.fromisoformat(row["timestamp"])
            if stamp.tzinfo is None or not lower - timedelta(seconds=30) <= stamp <= moment:
                raise AgentInventoryError("Invalid or stale agent snapshot")
            rows.append(row)
        cursor = result.get("after_key")
        if cursor is None:
            return rows, False
        if not isinstance(cursor, dict) or set(cursor) != {"id"}:
            raise AgentInventoryError("Invalid monitoring continuation")
        key = identity(cursor["id"])
        if (previous is not None and key < previous) or (after is not None and key <= after["id"]):
            raise AgentInventoryError("Non-advancing monitoring continuation")
        after = cursor
    raise AgentInventoryError("Agent inventory page budget exceeded; inventory retained")


def manager_pages(request, *, limit):
    """Read authorized manager results with explicit offsets and a stable total.

    The legacy manager API is not a point-in-time snapshot. A changed total or
    overlapping identities fail safely, and missing rows never imply deletion.
    """
    parameters(limit)
    rows, ids, names = [], set(), set()
    expected_total = None
    offset = 0
    deadline = time.monotonic() + SCAN_SECONDS
    for _ in range(PAGE_BUDGET):
        if time.monotonic() >= deadline:
            raise AgentInventoryError("Agent inventory scan timed out; inventory retained")
        size = min(PAGE_SIZE, limit + 1 - len(rows))
        payload = request(offset, size)
        if time.monotonic() >= deadline:
            raise AgentInventoryError("Agent inventory scan timed out; inventory retained")
        if not isinstance(payload, dict) or payload.get("error", 0) != 0:
            raise AgentInventoryError("Incomplete manager response")
        data = payload["data"]
        items = data["affected_items"]
        total = data["total_affected_items"]
        if (type(total) is not int or total < 0 or not isinstance(items, list)
                or len(items) > size or data.get("total_failed_items", 0) != 0 or data.get("failed_items")):
            raise AgentInventoryError("Incomplete manager inventory")
        if expected_total is None:
            expected_total = total
        elif expected_total != total:
            raise AgentInventoryError("Manager inventory changed during enumeration")
        if offset + len(items) > total or (not items and offset < total):
            raise AgentInventoryError("Manager pagination is incomplete")
        for row in items:
            if len(rows) == limit:
                return rows, True
            remember(row, ids, names, manager=True)
            rows.append(row)
        offset += len(items)
        if offset == total:
            return rows, False
    raise AgentInventoryError("Agent inventory page budget exceeded; inventory retained")
