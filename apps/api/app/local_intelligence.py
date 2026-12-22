"""Local administrator CLI; import independently verified snapshots from standard input."""
import argparse
from datetime import UTC, date, datetime
import sys

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models.organization import Organization
from app.services import local_intelligence as snapshots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("nvd", "kev", "epss", "attack", "osv"))
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--source-date", required=True, type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    if not settings.is_local_live() or not args.apply:
        parser.exit(1, "Only an explicitly approved local Live import is supported.\n")
    try:
        now = datetime.now(UTC)
        raw = sys.stdin.buffer.read(snapshots.MAX_BYTES + 1)
        snapshots.verify(raw, args.sha256, args.source_date, now)
        with SessionLocal.begin() as session:
            org = session.scalars(select(Organization).where(Organization.data_origin == "operator")).one()
            if args.source == "attack":
                matched = snapshots.import_attack(session, org.id, raw, args.sha256, args.source_date, now,
                                                   settings.attack_enterprise_version)
            else:
                matched = snapshots.import_snapshot(session, org.id, args.source, raw, args.sha256, args.source_date, now)
        print(f"Verified snapshot applied to {matched} records. No workflow fields changed.")
    except Exception:
        parser.exit(1, "Offline import failed; previous data retained. Check digest, format, date and local setup.\n")


if __name__ == "__main__":
    main()
