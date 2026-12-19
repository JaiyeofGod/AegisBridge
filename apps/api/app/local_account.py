"""Local Docker console only. No HTTP registration or password reset endpoint."""

import hashlib
import hmac
import json
import os
import re
import sys
from datetime import UTC, datetime

from sqlalchemy import select, text, update

from app.bootstrap import BootstrapError, bootstrap_administrator, validate_bootstrap_password
from app.core.db import SessionLocal
from app.models.auth import AuthSession, UserCredential
from app.models.identity import User
from app.models.integration import Integration
from app.models.organization import Organization
from app.security.passwords import hash_password
from app.services.audit_write import record_audit_event
from app.services.auth import normalize_email


def digest(key: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise BootstrapError("Invalid recovery key.")
    return hashlib.sha256(bytes.fromhex(key)).hexdigest()


def main() -> None:
    if os.getenv("AEGIS_LOCAL_LIVE") != "1":
        raise SystemExit("Only available in the local Live workspace.")
    action = sys.argv[1]
    with SessionLocal.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(18882142)"))
        org = db.scalar(select(Organization))
        if action == "status":
            print("ready" if org else "empty")
            return
        data = json.load(sys.stdin)
        email = normalize_email(data["email"])
        password = data["password"]
        if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise BootstrapError("Enter a valid email address.")
        validate_bootstrap_password(password, email)
        replacement = digest(data["new_key"])
        if action == "setup" and org is None:
            name, workspace = data["name"].strip(), data["organization"].strip()
            if not (1 <= len(name) <= 200 and 1 <= len(workspace) <= 200):
                raise BootstrapError("Name and organization must each be 1–200 characters.")
            bootstrap_administrator(db, email=email, password=password, display_name=name)
            db.flush()
            org = db.scalars(select(Organization)).one()
            org.name = workspace
            org.environment_label = "Local"
            db.add(
                Integration(
                    organization_id=org.id,
                    human_id="INT-0001",
                    name="Wazuh",
                    category="siem",
                    status="not_configured",
                    auth_state="Awaiting first sync",
                )
            )
            db.scalars(select(UserCredential)).one().recovery_digest = replacement
            return
        if action != "reset" or org is None or org.data_origin != "operator":
            raise BootstrapError("Cannot initialize this workspace.")
        row = db.scalar(
            select(UserCredential)
            .join(User)
            .where(
                User.organization_id == org.id, User.email == email, User.account_status == "active"
            )
            .with_for_update()
        )
        old = digest(data["key"])
        if not row or not row.recovery_digest or not hmac.compare_digest(row.recovery_digest, old):
            raise BootstrapError("Account or recovery key did not match.")
        if hmac.compare_digest(old, replacement):
            raise BootstrapError("Use a fresh key.")
        user = db.get(User, row.user_id)
        if not user:
            raise BootstrapError("Account unavailable.")
        record_audit_event(
            db,
            organization_id=org.id,
            action="LOCAL_PASSWORD_RESET",
            object_type="user",
            object_id=user.human_id,
            result="success",
            actor_user_id=user.id,
            actor_label=user.human_id,
            source="local_console",
        )
        row.password_hash = hash_password(password)
        row.recovery_digest = replacement
        db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == row.user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )


if __name__ == "__main__":
    try:
        main()
    except BootstrapError as error:
        raise SystemExit(str(error)) from None
