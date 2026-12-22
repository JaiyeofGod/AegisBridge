"""Verified offline intelligence imports. No source URLs, downloads or raw storage."""
from datetime import UTC, date, datetime, timedelta
from decimal import InvalidOperation
import csv
import hashlib
import hmac
import io
import json
import re

from sqlalchemy import select, text

from app.integrations.vulnerability.cisa_kev import parse_kev_catalog
from app.integrations.vulnerability.cve import canonical_cve
from app.integrations.vulnerability.epss import parse_epss_document
from app.integrations.vulnerability.models import FetchResult
from app.integrations.vulnerability.nvd import parse_nvd_document
from app.models.local_security import LocalOsvReference, LocalSnapshotImport
from app.models.vulnerability import CveRecord, EpssSnapshot, KevRecord, Vulnerability
from app.services.vulnerability_intelligence import _apply_nvd, _apply_epss, _upsert_kev

MAX_BYTES = 64 * 1024 * 1024
MAX_ROWS = 500_000
SOURCES = {"nvd", "kev", "epss", "attack", "osv"}
# Source timestamps, not import timestamps, determine freshness.
MAX_AGE = {"nvd": 30, "kev": 7, "epss": 3, "attack": 365, "osv": 30}


def verify(raw, digest, source_date, now):
    if not 0 < len(raw) <= MAX_BYTES or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Expected bounded bytes and an independent SHA-256.")
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), digest):
        raise ValueError("Snapshot digest mismatch.")
    if not date(2000, 1, 1) <= source_date <= now.date():
        raise ValueError("Invalid source publication date.")


def _object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON field.")
        obj[key] = value
    return obj


def _constant(_):
    raise ValueError("Nonfinite JSON number.")


def document(raw):
    body = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
    if not isinstance(body, dict):
        raise ValueError("Invalid snapshot structure.")
    return body


def _date(value):
    if not isinstance(value, str):
        raise ValueError("Missing source date.")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()


def parse(source, raw, source_date):
    if source == "epss":
        stream = io.StringIO(raw.decode("utf-8-sig"), newline="")
        header = stream.readline().strip()
        match = re.fullmatch(r"#model_version:v[0-9.]+,score_date:(.+)", header)
        if not match or _date(match[1]) != source_date:
            raise ValueError("EPSS model version or score date mismatch.")
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["cve", "epss", "percentile"]:
            raise ValueError("Unexpected EPSS columns.")
        entries = {}
        for i, row in enumerate(reader, 1):
            if i > MAX_ROWS or None in row or any(row[k] is None for k in reader.fieldnames):
                raise ValueError("Invalid EPSS row.")
            row["date"] = source_date.isoformat()
            value = parse_epss_document({"data": [row]})
            if len(value) != 1 or set(value) & entries.keys():
                raise ValueError("Malformed or duplicate EPSS row.")
            entries.update(value)
        if not entries:
            raise ValueError("Empty EPSS snapshot.")
        return entries
    body = document(raw)
    if source == "osv":
        rows = body.get("vulnerabilities", [body])
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise ValueError("Invalid OSV export.")
        entries = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid OSV entry.")
            advisory = row.get("id")
            if not isinstance(advisory, str) or not re.fullmatch(r"[A-Za-z0-9:_.-]{1,128}", advisory):
                raise ValueError("Invalid OSV identifier.")
            if not isinstance(row.get("modified"), str) or ("withdrawn" in row and not isinstance(row["withdrawn"], str)):
                raise ValueError("Invalid OSV timestamps.")
            modified = datetime.fromisoformat(row["modified"].replace("Z", "+00:00"))
            withdrawn = datetime.fromisoformat(row["withdrawn"].replace("Z", "+00:00")) if "withdrawn" in row else None
            if modified.tzinfo is None or modified.date() > source_date or (
                withdrawn is not None and (withdrawn.tzinfo is None or withdrawn.date() > source_date)
            ):
                raise ValueError("Invalid OSV timestamps.")
            aliases = row.get("aliases", [])
            if not isinstance(aliases, list) or len(aliases) > 1000 or any(
                not isinstance(a, str) or not re.fullmatch(r"[A-Za-z0-9:_.-]{1,128}", a) for a in aliases
            ):
                raise ValueError("Invalid OSV aliases.")
            cves = {canonical_cve(a) for a in [advisory, *aliases] if a.startswith("CVE-")}
            if advisory in entries:
                raise ValueError("Duplicate OSV entry.")
            entries[advisory] = (modified, withdrawn, cves)
        return entries
    if source == "kev":
        rows = body.get("vulnerabilities")
        if (not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS
                or type(body.get("count")) is not int or body["count"] != len(rows)
                or _date(body.get("dateReleased")) != source_date
                or not isinstance(body.get("catalogVersion"), str)):
            raise ValueError("Incomplete or misdated KEV catalog.")
        catalog = parse_kev_catalog(body)
        if catalog.malformed_cves or len(catalog.entries) != len(rows):
            raise ValueError("Malformed or duplicate KEV entry.")
        if any(entry.date_added > source_date for entry in catalog.entries.values()):
            raise ValueError("KEV entry newer than catalog.")
        return catalog.entries
    if source == "nvd":
        rows = body.get("vulnerabilities")
        # A complete export of a specific NVD batch, not a claim of global completeness.
        if (not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS
                or type(body.get("totalResults")) is not int or body["totalResults"] != len(rows)
                or body.get("startIndex") != 0 or _date(body.get("timestamp")) != source_date):
            raise ValueError("Incomplete or misdated NVD export.")
        entries = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("cve"), dict):
                raise ValueError("Malformed NVD row.")
            cve = canonical_cve(str(row["cve"].get("id", "")))
            item = parse_nvd_document({"vulnerabilities": [row]}, cve)
            if (item is None or cve in entries or item.modified_at is None or item.published_at is None
                    or item.modified_at.date() > source_date or item.published_at > item.modified_at
                    or (item.cvss_version is not None and item.cvss_version not in {"2.0", "3.0", "3.1", "4.0"})):
                raise ValueError("Malformed or duplicate NVD entry.")
            # Never erase prior severity because the source has an invalid or absent metric.
            entries[cve] = item
        return entries
    raise ValueError("Unsupported source.")


def apply(session, organization_id, source, entries, digest, source_date, now):
    if source not in {"nvd", "kev", "epss", "osv"}:
        raise ValueError("Unsupported source.")
    session.execute(text("SELECT pg_advisory_xact_lock(18882149)"))
    prior = session.scalar(select(LocalSnapshotImport).where(
        LocalSnapshotImport.organization_id == organization_id, LocalSnapshotImport.source == source,
    ).order_by(LocalSnapshotImport.source_date.desc(), LocalSnapshotImport.imported_at.desc()).limit(1))
    if prior and source == "kev" and (source_date < prior.source_date or (
        source_date == prior.source_date and digest != prior.sha256
    )):
        raise ValueError("Older or conflicting KEV catalog; previous facts retained.")
    stamp = datetime.combine(source_date, datetime.min.time(), tzinfo=UTC)
    rows = session.scalars(select(CveRecord).join(Vulnerability, Vulnerability.cve_record_id == CveRecord.id)
        .where(Vulnerability.organization_id == organization_id).distinct()).all()
    matched = 0
    if source == "osv":
        tracked = {row.cve_id for row in rows}
        affected = set()
        for advisory, (modified, withdrawn, aliases) in entries.items():
            existing = session.scalars(select(LocalOsvReference).where(
                LocalOsvReference.organization_id == organization_id,
                LocalOsvReference.advisory_id == advisory)).all()
            if any(row.modified_at > modified for row in existing):
                continue
            wanted = aliases & tracked
            for row in existing:
                # Only remove obsolete alias links when a newer authoritative record changes them.
                if row.cve_id not in wanted:
                    if row.modified_at == modified:
                        raise ValueError("Conflicting OSV aliases at the same revision.")
                    session.delete(row)
                else:
                    if row.modified_at == modified and row.withdrawn_at != withdrawn:
                        raise ValueError("Conflicting OSV withdrawal at the same revision.")
                    row.modified_at, row.withdrawn_at, row.snapshot_sha256 = modified, withdrawn, digest
                    wanted.remove(row.cve_id)
                    affected.add(row.cve_id)
            for cve_id in wanted:
                session.add(LocalOsvReference(organization_id=organization_id, advisory_id=advisory,
                    cve_id=cve_id, modified_at=modified, withdrawn_at=withdrawn, snapshot_sha256=digest))
                affected.add(cve_id)
        matched = len(affected)
    for cve in ([] if source == "osv" else rows):
        item = entries.get(cve.cve_id)
        if source == "nvd" and item is not None:
            if cve.source_modified_at and item.modified_at < cve.source_modified_at:
                continue
            if item.cvss_base_score is None and cve.cvss_base_score is not None:
                # Preserve an earlier known score rather than treating absent data as a downgrade.
                continue
            if cve.source_modified_at == item.modified_at and cve.cvss_base_score is not None and (
                cve.cvss_base_score != item.cvss_base_score or cve.cvss_vector != item.cvss_vector
            ):
                raise ValueError("Conflicting CVSS at the same source revision.")
            _apply_nvd(cve, FetchResult("updated", nvd=item), stamp)
            matched += 1
        elif source == "epss" and item is not None:
            prior_score = session.scalar(select(EpssSnapshot).where(EpssSnapshot.cve_record_id == cve.id,
                EpssSnapshot.observed_on == item.observed_on))
            if prior_score and (prior_score.epss != item.epss or prior_score.percentile != item.percentile):
                raise ValueError("Conflicting EPSS observation at the same date.")
            _apply_epss(session, cve, FetchResult("updated", epss={cve.cve_id: item}), cve.cve_id, stamp)
            matched += 1
        elif source == "kev":
            current = session.scalar(select(KevRecord).where(KevRecord.cve_record_id == cve.id))
            if cve.kev_checked_at and stamp < cve.kev_checked_at:
                continue
            if item is not None:
                _upsert_kev(session, cve, current, item, stamp)
                cve.kev_checked_at = stamp
                matched += 1
            elif current is None:
                # Only a complete, independently verified catalog can mark an absent CVE checked.
                cve.kev_checked_at = stamp
            # An omitted earlier positive stays positive with its original date; never delete it.
    return record_import(session, organization_id, source, digest, source_date, len(entries), matched, now)


def record_import(session, organization_id, source, digest, source_date, count, matched, now):
    record = session.scalar(select(LocalSnapshotImport).where(
        LocalSnapshotImport.organization_id == organization_id, LocalSnapshotImport.source == source,
        LocalSnapshotImport.sha256 == digest,
    ))
    if record is None:
        record = LocalSnapshotImport(organization_id=organization_id, source=source, source_date=source_date,
            sha256=digest, row_count=count, matched_count=matched, imported_at=now)
        session.add(record)
    else:
        if record.source_date != source_date or record.row_count != count:
            raise ValueError("Snapshot provenance conflict.")
        record.matched_count = matched
        record.imported_at = now
    return matched


def import_attack(session, organization_id, raw, digest, source_date, now, expected_version):
    from app.integrations.attack.parse import parse_enterprise_bundle
    from app.models.attack_catalog import AttackRelease
    from app.services.attack_sync import DOMAIN, _persist_catalog
    verify(raw, digest, source_date, now)
    body = document(raw)
    catalog = parse_enterprise_bundle(body, expected_version)
    if not catalog.tactics or not catalog.techniques or catalog.skipped_count or any(
        item.modified_at is None or item.modified_at.date() > source_date
        for item in (*catalog.tactics, *catalog.techniques)
    ):
        raise ValueError("Empty ATT&CK catalog.")
    session.execute(text("SELECT pg_advisory_xact_lock(18882149)"))
    prior = session.scalar(select(AttackRelease).where(AttackRelease.domain == DOMAIN,
        AttackRelease.version == catalog.release_version))
    if prior and prior.bundle_sha256 != digest:
        raise ValueError("Conflicting pinned ATT&CK release.")
    _persist_catalog(session, catalog, digest, now)
    count = len(catalog.tactics) + len(catalog.techniques)
    return record_import(session, organization_id, "attack", digest, source_date, count, count, now)


def import_snapshot(session, organization_id, source, raw, digest, source_date, now):
    verify(raw, digest, source_date, now)
    entries = parse(source, raw, source_date)
    return apply(session, organization_id, source, entries, digest, source_date, now)


def freshness(record, today):
    return "stale" if today - record.source_date > timedelta(days=MAX_AGE[record.source]) else "current"
