"""Live-only, organization-scoped workflow extensions. No external calls or response execution."""
from datetime import UTC, datetime
import csv
import hashlib
from decimal import InvalidOperation
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentPrincipal, DbSession, RequireCsrf, require_permissions, require_roles
from app.api.errors import ApiError
from app.models.dataset import Dataset, DatasetExperiment, DatasetVersion
from app.models.evidence import Evidence, EvidenceControlLink
from app.models.grc import Control, ControlMapping, ControlTest, Framework, FrameworkVersion
from app.models.identity import AccessReview, AccessReviewFinding, User, UserRole
from app.models.incident import Incident, IncidentEvent, IncidentEvidence, IncidentTask
from app.models.local_workflows import LocalAccessRequest, LocalCaseContext, LocalControlTrace, LocalControlTarget
from app.models.risk import Risk, RiskAssessment
from app.models.soc import AlertReference
from app.models.vulnerability import Vulnerability
from app.schemas.incidents import IncidentSeverity
from app.schemas.administration import UserRolesUpdate
from app.services.administration import replace_user_roles
from app.security.permissions import SEVEN_ROLES, permissions_for_roles
from app.services.audit_write import record_audit_event
from app.services import local_research
from app.storage.factory import get_object_storage

router = APIRouter(prefix="/api/v1/local/workflows")
PLAYBOOKS = {
    "authentication": ("Review source and account context", "Document containment decision", "Verify recovery and record lessons"),
    "endpoint": ("Review endpoint evidence", "Document owner-approved containment plan", "Verify remediation and recovery"),
    "network": ("Review authorized sensor context", "Document network containment decision", "Verify restored authorized connectivity"),
}
FRAMEWORKS = {"NIST-CSF": ("NIST CSF", "2.0"), "CIS": ("CIS Controls", "8.1"), "NIST-800-53": ("NIST SP 800-53", "5"),
              "NIST-800-171": ("NIST SP 800-171", "3"), "ISO-27001": ("ISO/IEC 27001", "2022"),
              "PCI-DSS": ("PCI DSS", "4.0.1")}
MAX_EVIDENCE = 32 * 1024 * 1024


def actor(session, principal):
    user = session.get(User, principal.user_id)
    if not user or user.organization.data_origin != "operator":
        raise ApiError(403, "forbidden", "Local operator required.")
    return user


def audit(session, user, action, kind, item, detail):
    record_audit_event(session, organization_id=user.organization_id, action=action, object_type=kind,
        object_id=item, result="success", actor_user_id=user.id, actor_label=user.human_id, detail=detail)


def identifier(prefix):
    return f"{prefix}-{uuid4().hex[:16].upper()}"


def scoped(session, cls, org, item, *, lock=False):
    query = select(cls).where(cls.organization_id == org, cls.human_id == item)
    row = session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ApiError(404, "not_found", "Local record not found.")
    return row


def checked_text(value):
    normalized = value.strip()
    if not normalized or any(ord(ch) < 32 and ch not in "\n\t" for ch in normalized):
        raise ApiError(422, "validation_error", "Text is empty or contains unsupported control characters.")
    return normalized


def manifest(value):
    # Hash canonical metadata; not a signature or proof of external origin.
    return {"manifest": value, "sha256": local_research.sha(value)}


def verified_evidence(evidence):
    obj = evidence.stored_object
    if obj is None or obj.size_bytes > MAX_EVIDENCE or not evidence.sha256 or obj.sha256 != evidence.sha256:
        raise ApiError(409, "conflict", "Evidence object or matching digest unavailable.")
    digest = hashlib.sha256()
    size = 0
    stream = None
    try:
        stream, _ = get_object_storage().get_stream(object_key=obj.object_key)
        for chunk in stream:
            size += len(chunk)
            if size > MAX_EVIDENCE or size > obj.size_bytes:
                raise ValueError("size")
            digest.update(chunk)
    except Exception:
        raise ApiError(409, "conflict", "Evidence could not be verified.") from None
    finally:
        if stream is not None and hasattr(stream, "close"):
            stream.close()
    if size != obj.size_bytes or digest.hexdigest() != obj.sha256:
        raise ApiError(409, "conflict", "Evidence integrity check failed.")
    return obj.sha256


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseCreate(Input):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=8000)
    severity: IncidentSeverity
    playbook: Literal["authentication", "endpoint", "network"]
    alert_id: str | None = Field(default=None, max_length=32)
    risk_id: str | None = Field(default=None, max_length=32)
    vulnerability_id: str | None = Field(default=None, max_length=32)


@router.post("/incidents", dependencies=[Depends(require_permissions("incident.manage"))])
def create_case(body: CaseCreate, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    refs = []
    for cls, item, perm in ((AlertReference, body.alert_id, "alert.read"), (Risk, body.risk_id, "risk.read"),
                            (Vulnerability, body.vulnerability_id, "vulnerability.read")):
        if item and not principal.has_permission(perm):
            raise ApiError(403, "forbidden", "Referenced record is not accessible.")
        refs.append(scoped(session, cls, user.organization_id, item).id if item else None)
    row = Incident(organization_id=user.organization_id, owner_user_id=user.id, human_id=identifier("INC"),
                   title=checked_text(body.title), summary=checked_text(body.summary), severity=body.severity, status="new")
    session.add(row)
    session.flush()
    session.add(LocalCaseContext(incident_id=row.id, alert_id=refs[0], risk_id=refs[1], vulnerability_id=refs[2], playbook=body.playbook))
    session.add(IncidentEvent(incident_id=row.id, summary=f"Case opened by {user.human_id}; playbook {body.playbook}."))
    for title in PLAYBOOKS[body.playbook]:
        session.add(IncidentTask(incident_id=row.id, human_id=identifier("TASK"), title=title, status="open", assignee_user_id=user.id))
    audit(session, user, "LOCAL_CASE_CREATE", "incident", row.human_id, "Manual review playbook created; no response executed.")
    session.commit()
    return {"id": row.human_id, "status": row.status, "task_count": 3}


class Note(Input):
    note: str = Field(min_length=3, max_length=4000)


@router.post("/incidents/{item}/notes", dependencies=[Depends(require_permissions("incident.manage"))])
def case_note(item: str, body: Note, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    row = scoped(session, Incident, user.organization_id, item, lock=True)
    if row.status in ("closed", "resolved"):
        raise ApiError(409, "conflict", "Closed case cannot be edited.")
    session.add(IncidentEvent(incident_id=row.id, summary=f"{user.human_id}: {checked_text(body.note)}"))
    audit(session, user, "LOCAL_CASE_NOTE", "incident", item, "Analyst timeline entry added.")
    session.commit()
    return {"id": item, "added": True}


class EvidenceLink(Input):
    evidence_id: str = Field(min_length=1, max_length=32)
    note: str = Field(min_length=3, max_length=1000)


@router.post("/incidents/{item}/evidence", dependencies=[Depends(require_permissions("incident.manage", "evidence.read", "evidence.download"))])
def case_evidence(item: str, body: EvidenceLink, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    row = scoped(session, Incident, user.organization_id, item, lock=True)
    if row.status in ("closed", "resolved"):
        raise ApiError(409, "conflict", "Closed case cannot be edited.")
    evidence = scoped(session, Evidence, user.organization_id, body.evidence_id, lock=True)
    digest = verified_evidence(evidence)
    link = session.scalar(select(IncidentEvidence).where(IncidentEvidence.incident_id == row.id, IncidentEvidence.evidence_id == evidence.id))
    if link is None:
        session.add(IncidentEvidence(incident_id=row.id, evidence_id=evidence.id, note=checked_text(body.note)))
        audit(session, user, "LOCAL_CASE_EVIDENCE", "incident", item, "Evidence bytes verified and linked.")
    session.commit()
    return {"id": item, "evidence_id": evidence.human_id, "sha256": digest}


@router.get("/incidents/{item}/manifest", dependencies=[Depends(require_permissions("incident.read", "alert.read", "risk.read", "vulnerability.read", "evidence.read", "evidence.download"))])
def case_manifest(item: str, session: DbSession, principal: CurrentPrincipal):
    user = actor(session, principal)
    row = scoped(session, Incident, user.organization_id, item)
    context = session.scalar(select(LocalCaseContext).where(LocalCaseContext.incident_id == row.id))
    linked = {}
    if context:
        for cls, attr in ((AlertReference, "alert_id"), (Risk, "risk_id"), (Vulnerability, "vulnerability_id")):
            target = session.get(cls, getattr(context, attr)) if getattr(context, attr) else None
            linked[attr] = target.human_id if target and target.organization_id == user.organization_id else None
    evidence = []
    for link in sorted(row.evidence_links, key=lambda x: x.evidence.human_id):
        if link.evidence.organization_id != user.organization_id:
            raise ApiError(409, "conflict", "Case has an invalid evidence relationship.")
        evidence.append({"id": link.evidence.human_id, "sha256": verified_evidence(link.evidence), "note": link.note})
    audit(session, user, "LOCAL_CASE_EXPORT", "incident", item, "Evidence verified for case manifest export.")
    session.commit()
    return manifest({"format": "local-case-v1", "id": item, "title": row.title, "summary": row.summary,
        "severity": row.severity, "status": row.status, "owner": row.owner.human_id if row.owner else None,
        "playbook": context.playbook if context else None, "links": linked,
        "timeline": [{"occurred_at": e.occurred_at.isoformat(), "summary": e.summary} for e in sorted(row.events, key=lambda x: (x.occurred_at, x.id))],
        "tasks": [{"id": t.human_id, "title": t.title, "status": t.status} for t in sorted(row.tasks, key=lambda x: x.human_id)],
        "evidence": evidence})


class RiskCreate(Input):
    title: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=8000)
    likelihood: int = Field(ge=1, le=5, strict=True)
    impact: int = Field(ge=1, le=5, strict=True)


@router.post("/risks", dependencies=[Depends(require_permissions("risk.manage"))])
def create_risk(body: RiskCreate, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    row = Risk(organization_id=user.organization_id, owner_user_id=user.id, human_id=identifier("RISK"),
        title=checked_text(body.title), statement=checked_text(body.statement), status="open", methodology="likelihood_impact")
    session.add(row)
    session.flush()
    session.add(RiskAssessment(risk_id=row.id, likelihood=body.likelihood, impact=body.impact, is_current=True))
    audit(session, user, "LOCAL_RISK_CREATE", "risk", row.human_id, "Risk and explicit likelihood/impact recorded.")
    session.commit()
    return {"id": row.human_id, "score": body.likelihood * body.impact}


class ControlCreate(Input):
    framework: Literal["NIST-CSF", "CIS", "NIST-800-53", "NIST-800-171", "ISO-27001", "PCI-DSS"]
    code: str = Field(pattern=r"^[A-Za-z0-9()._-]{1,32}$")
    title: str = Field(min_length=1, max_length=200)


@router.post("/controls", dependencies=[Depends(require_permissions("control.manage"))])
def create_control(body: ControlCreate, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    session.execute(text("SELECT pg_advisory_xact_lock(18882152)"))
    name, release = FRAMEWORKS[body.framework]
    framework = session.scalar(select(Framework).where(Framework.code == body.framework))
    if framework is None:
        framework = Framework(code=body.framework, name=name)
        session.add(framework)
        session.flush()
    version = session.scalar(select(FrameworkVersion).where(FrameworkVersion.framework_id == framework.id, FrameworkVersion.version_label == release))
    if version is None:
        version = FrameworkVersion(framework_id=framework.id, version_label=release, is_current=True)
        session.add(version)
        session.flush()
    if session.scalar(select(Control.id).where(Control.organization_id == user.organization_id, Control.control_code == body.code)):
        raise ApiError(409, "conflict", "Control code already exists in the workspace.")
    row = Control(organization_id=user.organization_id, framework_version_id=version.id,
                  human_id=identifier("CTRL"), control_code=body.code, title=checked_text(body.title))
    session.add(row)
    session.flush()
    audit(session, user, "LOCAL_CONTROL_CREATE", "control", row.human_id, "Operator-provided reference and title; not an official mapping.")
    session.commit()
    return {"id": row.human_id, "framework": body.framework, "version": release}


class Reference(Input):
    target_id: str = Field(min_length=1, max_length=32)


@router.post("/controls/{item}/mapping", dependencies=[Depends(require_permissions("control.manage"))])
def map_control(item: str, body: Reference, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    session.execute(text("SELECT pg_advisory_xact_lock(18882152)"))
    first = scoped(session, Control, user.organization_id, item)
    second = scoped(session, Control, user.organization_id, body.target_id)
    if first.id == second.id:
        raise ApiError(422, "validation_error", "Cannot map a control to itself.")
    exists = session.scalar(select(ControlMapping.id).where(ControlMapping.source_control_id == first.id, ControlMapping.target_control_id == second.id))
    if not exists:
        session.add(ControlMapping(source_control_id=first.id, target_control_id=second.id, mapping_type="operator_reference"))
        audit(session, user, "LOCAL_CONTROL_MAP", "control", item, "Operator-declared relationship, not framework equivalence.")
    session.commit()
    return {"id": item, "target_id": body.target_id}


class TestTrace(Input):
    test_id: str = Field(min_length=1, max_length=32)
    evidence_id: str = Field(min_length=1, max_length=32)


@router.post("/controls/{item}/trace", dependencies=[Depends(require_permissions("control.manage", "evidence.read", "evidence.download"))])
def trace_control(item: str, body: TestTrace, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    control = scoped(session, Control, user.organization_id, item, lock=True)
    test = session.scalar(select(ControlTest).where(ControlTest.control_id == control.id, ControlTest.human_id == body.test_id))
    if test is None:
        raise ApiError(404, "not_found", "Control test not found.")
    evidence = scoped(session, Evidence, user.organization_id, body.evidence_id, lock=True)
    digest = verified_evidence(evidence)
    prior = session.scalar(select(LocalControlTrace).where(LocalControlTrace.test_id == test.id, LocalControlTrace.evidence_id == evidence.id))
    if prior and prior.sha256 != digest:
        raise ApiError(409, "conflict", "Original test evidence digest differs.")
    if not prior:
        session.add(LocalControlTrace(test_id=test.id, evidence_id=evidence.id, sha256=digest))
        if not session.scalar(select(EvidenceControlLink.id).where(EvidenceControlLink.control_id == control.id, EvidenceControlLink.evidence_id == evidence.id)):
            session.add(EvidenceControlLink(control_id=control.id, evidence_id=evidence.id))
        audit(session, user, "LOCAL_CONTROL_TRACE", "control", item, "Test-to-evidence link verified.")
    session.commit()
    return {"control_id": item, "test_id": body.test_id, "evidence_id": body.evidence_id, "sha256": digest}


@router.get("/risks/{item}/trace", dependencies=[Depends(require_permissions("risk.read", "control.read", "evidence.read"))])
def risk_trace(item: str, session: DbSession, principal: CurrentPrincipal):
    user = actor(session, principal)
    risk = scoped(session, Risk, user.organization_id, item)
    controls = []
    for link in sorted(risk.control_links, key=lambda x: x.control.human_id):
        control = link.control
        if control.organization_id != user.organization_id:
            continue
        tests = []
        for test in sorted(control.tests, key=lambda x: x.human_id):
            records = session.scalars(select(LocalControlTrace).where(LocalControlTrace.test_id == test.id)).all()
            evidence = []
            for record in records:
                obj = session.get(Evidence, record.evidence_id)
                if obj and obj.organization_id == user.organization_id:
                    evidence.append({"id": obj.human_id, "linked_sha256": record.sha256,
                                     "metadata_matches": obj.sha256 == record.sha256 and obj.stored_object is not None})
            tests.append({"id": test.human_id, "result": test.result, "evidence": evidence})
        controls.append({"id": control.human_id, "code": control.control_code, "tests": tests})
    return {"risk_id": item, "controls": controls, "treatments": [{"strategy": t.strategy, "status": t.status} for t in risk.treatments],
            "scope": "relationships; evidence bytes checked on link, metadata match is not fresh verification"}


class AccessRequest(Input):
    role_name: str = Field(min_length=1, max_length=80)
    rationale: str = Field(min_length=3, max_length=2000)


@router.post("/access/requests")
def request_access(body: AccessRequest, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    if body.role_name not in SEVEN_ROLES:
        raise ApiError(422, "validation_error", "Unknown role.")
    session.execute(text("SELECT pg_advisory_xact_lock(18882153)"))
    prior = session.scalar(select(LocalAccessRequest).where(LocalAccessRequest.requester_id == user.id,
        LocalAccessRequest.role_name == body.role_name, LocalAccessRequest.status == "pending"))
    if prior:
        raise ApiError(409, "conflict", "Pending request already exists.")
    row = LocalAccessRequest(organization_id=user.organization_id, human_id=identifier("ARQ"),
        requester_id=user.id, role_name=body.role_name, rationale=checked_text(body.rationale), status="pending")
    session.add(row)
    audit(session, user, "LOCAL_ACCESS_REQUEST", "access_request", row.human_id, "Role requested; no grant made.")
    session.commit()
    return {"id": row.human_id, "status": row.status}


class Decision(Input):
    decision: Literal["approve", "deny"]
    note: str = Field(min_length=3, max_length=2000)


@router.post("/access/requests/{item}/decision", dependencies=[Depends(require_permissions("user.role.manage"))])
def decide_access(item: str, body: Decision, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    row = scoped(session, LocalAccessRequest, user.organization_id, item, lock=True)
    if row.requester_id == user.id:
        raise ApiError(403, "forbidden", "Requester cannot review their own request.")
    if row.status != "pending":
        raise ApiError(409, "conflict", "Request already decided.")
    row.status = "approved_pending_grant" if body.decision == "approve" else "denied"
    row.reviewer_id, row.decision_note, row.decided_at = user.id, checked_text(body.note), datetime.now(UTC)
    audit(session, user, "LOCAL_ACCESS_DECISION", "access_request", item, f"{row.status}; no role changed.")
    session.commit()
    return {"id": item, "status": row.status}


@router.post("/access/requests/{item}/grant", dependencies=[Depends(require_permissions("administration.manage", "user.role.manage"))])
def grant_access(item: str, body: Note, session: DbSession, principal: RequireCsrf):
    """Fulfill one approved request atomically, without replacing unrelated roles."""
    user = actor(session, principal)
    justification = checked_text(body.note)
    session.execute(text("SELECT pg_advisory_xact_lock(18882155)"))
    row = scoped(session, LocalAccessRequest, user.organization_id, item, lock=True)
    if row.requester_id == user.id:
        raise ApiError(403, "forbidden", "Requester cannot grant their own request.")
    if row.status != "approved_pending_grant" or not row.reviewer_id or row.reviewer_id == row.requester_id:
        raise ApiError(409, "conflict", "An independently approved pending grant is required.")
    subject = session.scalar(select(User).where(User.id == row.requester_id, User.organization_id == user.organization_id)
        .options(selectinload(User.role_links).selectinload(UserRole.role)).with_for_update())
    if not subject or subject.account_status.lower() != "active":
        raise ApiError(409, "conflict", "Requester must be an active local account.")
    roles = {link.role.name for link in subject.role_links if link.role.organization_id == user.organization_id}
    if row.role_name in roles:
        raise ApiError(409, "conflict", "Requested role is already held; no additional grant was made.")
    roles.add(row.role_name)
    replace_user_roles(session, principal, subject.human_id, UserRolesUpdate(roles=sorted(roles)), commit=False)
    row.status = "granted"
    audit(session, user, "LOCAL_ACCESS_GRANT", "access_request", item, f"Granted {row.role_name}; {justification}")
    session.commit()
    return {"id": item, "status": "granted", "requester": subject.human_id, "role": row.role_name}


@router.get("/access/requests")
def list_access_requests(session: DbSession, principal: CurrentPrincipal):
    user = actor(session, principal)
    query = select(LocalAccessRequest).where(LocalAccessRequest.organization_id == user.organization_id)
    if not principal.has_permission("user.role.manage"):
        query = query.where(LocalAccessRequest.requester_id == user.id)
    rows = session.scalars(query.order_by(LocalAccessRequest.created_at.desc()).limit(100)).all()
    return [{"id": r.human_id, "role": r.role_name, "status": r.status, "rationale": r.rationale,
             "requester": session.get(User, r.requester_id).human_id, "decision_note": r.decision_note} for r in rows]


class ReviewCreate(Input):
    name: str = Field(min_length=1, max_length=200)


@router.post("/access/reviews", dependencies=[Depends(require_permissions("user.role.manage"))])
def create_review(body: ReviewCreate, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    users = session.scalars(select(User).where(User.organization_id == user.organization_id)
        .options(selectinload(User.role_links).selectinload(UserRole.role)).limit(1001)).all()
    if len(users) > 1000:
        raise ApiError(422, "validation_error", "Review limit exceeded.")
    row = AccessReview(organization_id=user.organization_id, human_id=identifier("ARL"), name=checked_text(body.name), status="in_progress")
    session.add(row)
    session.flush()
    for subject in users:
        roles = sorted(link.role.name for link in subject.role_links if link.role.organization_id == user.organization_id)
        session.add(AccessReviewFinding(access_review_id=row.id, user_id=subject.id, status="open",
            finding=f"Account status: {subject.account_status}; roles: {', '.join(roles)}; permissions: {', '.join(permissions_for_roles(roles))}"))
    audit(session, user, "LOCAL_ACCESS_REVIEW_OPEN", "access_review", row.human_id, f"Snapshot of {len(users)} accounts.")
    session.commit()
    return {"id": row.human_id, "findings": len(users)}


class ReviewDecision(Input):
    decision: Literal["retain", "remediate"]
    note: str = Field(min_length=3, max_length=2000)


@router.post("/access/reviews/{item}/{subject_id}", dependencies=[Depends(require_permissions("user.role.manage"))])
def review_subject(item: str, subject_id: str, body: ReviewDecision, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    review = scoped(session, AccessReview, user.organization_id, item, lock=True)
    subject = scoped(session, User, user.organization_id, subject_id)
    if subject.id == user.id:
        raise ApiError(403, "forbidden", "Reviewer cannot review their own access.")
    if not item.startswith("ARL-") or review.status != "in_progress":
        raise ApiError(409, "conflict", "Not an open local review.")
    finding = session.scalar(select(AccessReviewFinding).where(AccessReviewFinding.access_review_id == review.id, AccessReviewFinding.user_id == subject.id))
    if not finding or finding.status != "open":
        raise ApiError(409, "conflict", "Finding unavailable or already decided.")
    finding.status = "retained" if body.decision == "retain" else "remediation_required"
    finding.finding += f"\nReviewed by {user.human_id}: {checked_text(body.note)}"
    audit(session, user, "LOCAL_ACCESS_REVIEW_DECISION", "access_review", item, f"{subject_id}: {finding.status}. No grant changed.")
    if all(f.status != "open" for f in review.findings):
        review.status = "completed"
    session.commit()
    return {"id": review.human_id, "status": review.status}


@router.get("/access/reviews/{item}/report", dependencies=[Depends(require_permissions("administration.read", "audit.read"))])
def review_report(item: str, session: DbSession, principal: CurrentPrincipal):
    user = actor(session, principal)
    review = scoped(session, AccessReview, user.organization_id, item)
    return manifest({"format": "local-access-review-v1", "id": item, "name": review.name, "status": review.status,
        "opened_at": review.opened_at.isoformat(), "findings": [{"user": f.user.human_id, "status": f.status, "snapshot_and_decision": f.finding}
            for f in sorted(review.findings, key=lambda x: x.user.human_id) if f.user.organization_id == user.organization_id]})


class ResearchImport(Input):
    name: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=200)
    revision: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    license: str = Field(min_length=1, max_length=120)
    authorized: StrictBool
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    content: str = Field(min_length=1, max_length=1_000_000)


@router.post("/research/evaluate", dependencies=[Depends(require_permissions("dataset.manage"))])
def research(body: ResearchImport, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    if not body.authorized:
        raise ApiError(403, "forbidden", "Dataset use authorization required.")
    name, source, license_label = map(checked_text, (body.name, body.source, body.license))
    try:
        result = local_research.evaluate(body.content.encode(), body.sha256)
    except (ValueError, csv.Error, InvalidOperation, OverflowError):
        raise ApiError(422, "invalid_dataset", "Digest, numeric CSV format, split or resource limit invalid.") from None
    session.execute(text("SELECT pg_advisory_xact_lock(18882154)"))
    dataset = session.scalar(select(Dataset).where(Dataset.organization_id == user.organization_id,
        Dataset.name == name, Dataset.source_label == source))
    if dataset is None:
        dataset = Dataset(organization_id=user.organization_id, human_id=identifier("DS"), name=name, source_label=source,
            license_label=license_label, verification_status="digest_checked_operator_authorized", status="ready",
            purpose="Offline numerical classification", notes="No raw rows retained. License declared by operator, not independently verified.")
        session.add(dataset)
        session.flush()
    elif dataset.license_label != license_label:
        raise ApiError(409, "conflict", "License metadata conflicts with existing dataset.")
    version = session.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset.id, DatasetVersion.version_label == body.revision))
    if version:
        if version.artifact_sha256 != body.sha256:
            raise ApiError(409, "conflict", "Revision digest conflict.")
        existing = session.scalars(select(DatasetExperiment).where(DatasetExperiment.dataset_version_id == version.id)).all()
        if len(existing) != 2 or {e.name: e.model_sha256 for e in existing} != {e["algorithm"]: local_research.sha(e["model"]) for e in result["experiments"]} or any(e.manifest_sha256 != local_research.sha(result) for e in existing):
            raise ApiError(409, "conflict", "Existing revision has different experiment lineage.")
        return {"dataset_id": dataset.human_id, "revision": body.revision, "reused": True, "result": result}
    now = datetime.now(UTC)
    version = DatasetVersion(dataset_id=dataset.id, version_label=body.revision, source_type="local_numeric_csv",
        source_revision=body.revision, ingestion_status="ready", validation_status="passed", ingested_at=now,
        artifact_sha256=body.sha256, row_count=result["train_rows"] + result["test_rows"], column_count=result["feature_count"]+2,
        byte_size=len(body.content.encode()), profile={"derived": True, "derivation_profile": "operator_numeric_v1"})
    session.add(version)
    session.flush()
    for experiment in result["experiments"]:
        algo = experiment["algorithm"]
        session.add(DatasetExperiment(dataset_version_id=version.id, human_id=identifier("EXP"),
            name=algo, status="completed", experiment_type="binary_classification", approach=algo,
            started_at=now, completed_at=now, config={"profile": result["algorithm_version"], "feature_count": result["feature_count"]},
            metrics=experiment["metrics"], metrics_summary=f"Holdout accuracy: {experiment['metrics']['accuracy']}",
            model_sha256=local_research.sha(experiment["model"]), manifest_sha256=local_research.sha(result),
            notes="Operator-approved numeric features; not validated on deployed phishing telemetry. Export model from result; raw rows not stored."))
    audit(session, user, "LOCAL_RESEARCH_EVALUATION", "dataset", dataset.human_id, "Two bounded offline experiments completed.")
    session.commit()
    return {"dataset_id": dataset.human_id, "revision": body.revision, "reused": False, "result": result}


class Target(Input):
    status: Literal["implemented", "partially_implemented", "not_implemented", "not_applicable"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.put("/controls/{item}/target", dependencies=[Depends(require_permissions("control.manage"))])
def set_target(item: str, body: Target, session: DbSession, principal: RequireCsrf):
    user = actor(session, principal)
    control = scoped(session, Control, user.organization_id, item, lock=True)
    row = session.scalar(select(LocalControlTarget).where(LocalControlTarget.control_id == control.id))
    if row is None:
        row = LocalControlTarget(control_id=control.id, target_status=body.status, rationale=checked_text(body.rationale))
        session.add(row)
    else:
        row.target_status, row.rationale = body.status, checked_text(body.rationale)
    audit(session, user, "LOCAL_PROFILE_TARGET", "control", item, "Operator-declared target status.")
    session.commit()
    return {"id": item, "target": body.status}


@router.get("/controls/profile", dependencies=[Depends(require_permissions("control.read"))])
def control_profile(session: DbSession, principal: CurrentPrincipal):
    user = actor(session, principal)
    rows = session.scalars(select(Control).where(Control.organization_id == user.organization_id)
        .order_by(Control.human_id).limit(1001)).all()
    if len(rows) > 1000:
        raise ApiError(422, "validation_error", "Profile exceeds export limit.")
    items = []
    for row in rows:
        current = max(row.implementations, key=lambda x: (x.updated_at, x.id), default=None)
        target = session.scalar(select(LocalControlTarget).where(LocalControlTarget.control_id == row.id))
        items.append({"id": row.human_id, "code": row.control_code,
                      "framework": row.framework_version.framework.code, "version": row.framework_version.version_label,
                      "current": current.status if current else "not_assessed",
                      "target": target.target_status if target else "not_set",
                      "target_rationale": target.rationale if target else None})
    return manifest({"format": "local-control-profile-v1", "scope": "operator-declared references, not certification",
                     "controls": items})



class FrameworkImport(Input):
    framework: Literal["NIST-CSF", "CIS", "NIST-800-53", "NIST-800-171", "ISO-27001", "PCI-DSS"]
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    authorized: StrictBool
    content: str = Field(min_length=1, max_length=500_000)


@router.post("/controls/import", dependencies=[Depends(require_permissions("control.manage"))])
def import_controls(body: FrameworkImport, session: DbSession, principal: RequireCsrf):
    """Import separately acquired licensed references; never claim official mappings."""
    from app.services.local_catalog import framework_rows
    user = actor(session, principal)
    if not body.authorized:
        raise ApiError(403, "forbidden", "Explicit content authorization is required.")
    try:
        rows = framework_rows(body.content, body.sha256)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ApiError(422, "invalid_report", "Invalid framework snapshot or digest.") from None
    session.execute(text("SELECT pg_advisory_xact_lock(18882152)"))
    name, release = FRAMEWORKS[body.framework]
    framework = session.scalar(select(Framework).where(Framework.code == body.framework))
    if framework is None:
        framework = Framework(code=body.framework, name=name)
        session.add(framework)
        session.flush()
    version = session.scalar(select(FrameworkVersion).where(FrameworkVersion.framework_id == framework.id, FrameworkVersion.version_label == release))
    if version is None:
        version = FrameworkVersion(framework_id=framework.id, version_label=release, is_current=True)
        session.add(version)
        session.flush()
    existing = {row.control_code: row for row in session.scalars(select(Control).where(
        Control.organization_id == user.organization_id, Control.control_code.in_([r["code"] for r in rows])))}
    additions = []
    for entry in rows:
        prior = existing.get(entry["code"])
        if prior:
            if prior.framework_version_id != version.id or prior.title != entry["title"] or prior.family != entry["family"]:
                raise ApiError(409, "conflict", "An existing control differs; no controls overwritten.")
        else:
            additions.append(Control(organization_id=user.organization_id, framework_version_id=version.id,
                human_id=identifier("CTRL"), control_code=entry["code"], title=entry["title"], family=entry["family"]))
    session.add_all(additions)
    audit(session, user, "LOCAL_FRAMEWORK_IMPORT", "framework", body.framework,
          f"Version {release}; digest {body.sha256}; added {len(additions)}; preserved {len(existing)}.")
    session.commit()
    return {"added": len(additions), "preserved": len(existing), "version": release, "sha256": body.sha256}


class VendorCreate(Input):
    name: str = Field(min_length=1, max_length=200)
    service: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=2000)


@router.post("/vendors", dependencies=[Depends(require_permissions("risk.manage"))])
def create_vendor(body: VendorCreate, session: DbSession, principal: RequireCsrf):
    from app.models.vendor import Vendor, VendorService
    user = actor(session, principal)
    name = checked_text(body.name)
    session.execute(text("SELECT pg_advisory_xact_lock(18882153)"))
    if session.scalar(select(Vendor.id).where(Vendor.organization_id == user.organization_id, Vendor.name == name)):
        raise ApiError(409, "conflict", "Vendor already exists.")
    vendor = Vendor(organization_id=user.organization_id, human_id=identifier("VND"), name=name, status="pending_review")
    session.add(vendor)
    session.flush()
    session.add(VendorService(vendor_id=vendor.id, name=checked_text(body.service), description=checked_text(body.description)))
    audit(session, user, "LOCAL_VENDOR_CREATE", "vendor", vendor.human_id, "Vendor and service registered for review.")
    session.commit()
    return {"id": vendor.human_id, "status": vendor.status}


class VendorReview(Input):
    outcome: Literal["pending_review", "approved", "conditional", "rejected"]
    notes: str = Field(min_length=3, max_length=4000)
    severity: Literal["informational", "low", "medium", "high", "critical"]
    finding: str = Field(min_length=3, max_length=2000)


@router.post("/vendors/{item}/assessments", dependencies=[Depends(require_permissions("risk.manage"))])
def assess_vendor(item: str, body: VendorReview, session: DbSession, principal: RequireCsrf):
    from app.models.vendor import Vendor, VendorAssessment, VendorFinding
    user = actor(session, principal)
    vendor = scoped(session, Vendor, user.organization_id, item, lock=True)
    # Approval is a human risk decision, not a numerical score or outside certification.
    if body.outcome == "approved" and not principal.has_permission("risk.accept"):
        raise ApiError(403, "forbidden", "Risk acceptance permission required.")
    if body.outcome == "approved" and body.severity in {"high", "critical"}:
        raise ApiError(409, "conflict", "High or critical finding requires conditional or rejected review.")
    assessment = VendorAssessment(vendor_id=vendor.id, outcome=body.outcome, notes=checked_text(body.notes))
    session.add(assessment)
    session.flush()
    session.add(VendorFinding(vendor_assessment_id=assessment.id, summary=checked_text(body.finding), severity=body.severity))
    vendor.status = body.outcome
    audit(session, user, "LOCAL_VENDOR_ASSESS", "vendor", item, f"Manual assessment {assessment.id}; outcome {body.outcome}.")
    session.commit()
    return {"id": item, "assessment_id": str(assessment.id), "status": vendor.status}


@router.get("/vendors", dependencies=[Depends(require_permissions("risk.read"))])
def list_vendors(session: DbSession, principal: CurrentPrincipal):
    from app.models.vendor import Vendor
    user = actor(session, principal)
    rows = session.scalars(select(Vendor).where(Vendor.organization_id == user.organization_id)
                           .order_by(Vendor.human_id).limit(101)).all()
    return {"items": [{"id": x.human_id, "name": x.name, "status": x.status} for x in rows[:100]],
            "truncated": len(rows) > 100}


@router.get("/vendors/{item}", dependencies=[Depends(require_permissions("risk.read"))])
def vendor_detail(item: str, session: DbSession, principal: CurrentPrincipal):
    from app.models.vendor import Vendor, VendorAssessment
    user = actor(session, principal)
    vendor = scoped(session, Vendor, user.organization_id, item)
    rows = session.scalars(select(VendorAssessment).where(VendorAssessment.vendor_id == vendor.id)
                           .order_by(VendorAssessment.assessed_at.desc(), VendorAssessment.id).limit(101)).all()
    return {"id": item, "name": vendor.name, "status": vendor.status,
        "services": [{"name": s.name, "description": s.description} for s in vendor.services],
        "assessments": [{"id": str(a.id), "outcome": a.outcome, "notes": a.notes,
                         "assessed_at": a.assessed_at.isoformat(),
                         "findings": [{"summary": f.summary, "severity": f.severity} for f in a.findings]}
                        for a in rows[:100]], "truncated": len(rows) > 100}


class SigmaReviewImport(Input):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content: str = Field(min_length=1, max_length=100_000)
    authorized: StrictBool


@router.post("/sigma/reviews", dependencies=[Depends(require_permissions("detection.manage"))])
def import_sigma_review(body: SigmaReviewImport, session: DbSession, principal: RequireCsrf):
    from app.models.detection import Detection, DetectionVersion, ValidationRun
    from app.services.local_catalog import sigma_report
    user = actor(session, principal)
    if not body.authorized:
        raise ApiError(403, "forbidden", "Explicit local report authorization required.")
    try:
        report = sigma_report(body.content, body.sha256)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ApiError(422, "invalid_report", "Invalid Sigma report or digest.") from None
    session.execute(text("SELECT pg_advisory_xact_lock(18882154)"))
    marker = "sigma-review:" + body.sha256
    count = 0
    for row in report["rules"]:
        ref = "sigma:" + row["id"]
        detection = session.scalar(select(Detection).where(Detection.organization_id == user.organization_id,
                                                           Detection.sigma_reference == ref))
        if detection is None:
            detection = Detection(organization_id=user.organization_id, human_id=identifier("DET"),
                name=ref, status="experimental", sigma_reference=ref, data_source="operator supplied normalized events",
                wazuh_mapping_status="not_deployed", validation_state="not_validated")
            session.add(detection)
            session.flush()
        label = report["rules_sha256"][:32]
        version_row = session.scalar(select(DetectionVersion).where(DetectionVersion.detection_id == detection.id,
                                                                    DetectionVersion.version_label == label))
        summary = "Sigma rule collection SHA-256: " + report["rules_sha256"]
        if version_row and version_row.logic_summary != summary:
            raise ApiError(409, "conflict", "Rule version identity conflict.")
        if version_row is None:
            version_row = DetectionVersion(detection_id=detection.id, version_label=label, logic_summary=summary, is_current=False)
            session.add(version_row)
            session.flush()
        if session.scalar(select(ValidationRun.id).where(ValidationRun.detection_version_id == version_row.id,
                                                        ValidationRun.notes.startswith(marker))) is None:
            session.add(ValidationRun(detection_version_id=version_row.id, result="not_validated",
                notes=f"{marker}; engine {report['engine_version']}; events {report['event_count']}; matches {row['matches']}; event digest {report['events_sha256']}"))
            count += 1
    audit(session, user, "LOCAL_SIGMA_REVIEW", "detection", "sigma-import",
          f"Imported {count} rule review records. No validation or deployment claim.")
    session.commit()
    return {"added": count, "rules": len(report["rules"]), "sha256": body.sha256, "coverage": "operator_report_not_independently_verified"}


@router.get("/sigma/reviews", dependencies=[Depends(require_permissions("detection.read"))])
def list_sigma_reviews(session: DbSession, principal: CurrentPrincipal):
    from app.models.detection import Detection, DetectionVersion, ValidationRun
    user = actor(session, principal)
    rows = session.execute(select(Detection, DetectionVersion, ValidationRun)
        .join(DetectionVersion, DetectionVersion.detection_id == Detection.id)
        .join(ValidationRun, ValidationRun.detection_version_id == DetectionVersion.id)
        .where(Detection.organization_id == user.organization_id, ValidationRun.notes.startswith("sigma-review:"))
        .order_by(ValidationRun.ran_at.desc(), ValidationRun.id).limit(101)).all()
    return {"items": [{"id": d.human_id, "rule": d.sigma_reference, "collection": v.logic_summary,
                       "report": run.notes, "reviewed_at": run.ran_at.isoformat()} for d,v,run in rows[:100]],
            "truncated": len(rows) > 100, "coverage": "operator_report_not_independently_verified"}


class ManualIndicator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    indicator_subtype: Literal["ipv4", "ipv6", "domain", "url", "md5", "sha1", "sha256"]
    value: str = Field(min_length=1, max_length=2048)
    summary: str = Field(min_length=1, max_length=2000)


@router.post("/indicators", dependencies=[Depends(require_roles("Administrator")),
    Depends(require_permissions("threat_intel.read"))])
def add_manual_indicator(body: ManualIndicator, session: DbSession, principal: RequireCsrf):
    from app.models.threat_intel import ThreatIndicator, ThreatIntelSource
    from app.integrations.threat_intel.normalize import normalize_domain, normalize_ip, normalize_hash, normalize_url
    user = actor(session, principal)
    subtype = body.indicator_subtype
    if subtype in {"ipv4", "ipv6"}:
        parsed = normalize_ip(body.value)
        value = parsed[1] if parsed and parsed[0] == subtype else None
        kind = "ip"
    elif subtype == "domain":
        value, kind = normalize_domain(body.value), "domain"
    elif subtype == "url":
        value, kind = normalize_url(body.value), "url"
    else:
        value, kind = normalize_hash(body.value, subtype), "file_hash"
    if not value or not body.summary.strip():
        raise ApiError(422, "invalid_indicator", "Check the indicator type, value and observation notes.")
    # Serialize manual source initialization and duplicate detection.
    session.execute(text("SELECT pg_advisory_xact_lock(18882149)"))
    source = session.scalar(select(ThreatIntelSource).where(
        ThreatIntelSource.organization_id == user.organization_id, ThreatIntelSource.provider == "local_manual"))
    if source is None:
        source = ThreatIntelSource(organization_id=user.organization_id, human_id=identifier("SRC"),
            name="Local analyst observations", provider="local_manual", purpose="Manually recorded indicators",
            connection_status="reference_only", notes="No external feed or automated verification.")
        session.add(source)
        session.flush()
    if session.scalar(select(ThreatIndicator.id).where(ThreatIndicator.source_id == source.id,
        ThreatIndicator.indicator_subtype == subtype, ThreatIndicator.normalized_value == value)):
        raise ApiError(409, "duplicate_indicator", "This local indicator is already recorded.")
    now = datetime.now(UTC)
    row = ThreatIndicator(organization_id=user.organization_id, source_id=source.id,
        human_id=identifier("IOC"), indicator_type=kind, indicator_subtype=subtype,
        value=value, normalized_value=value, status="active", internal_match=False,
        first_seen=now, last_seen=now, summary=body.summary.strip(), tags=["manual"])
    session.add(row)
    audit(session, user, "LOCAL_INDICATOR_CREATE", "indicator", row.human_id,
          "Analyst observation recorded; not a confirmed compromise.")
    session.commit()
    return {"id": row.human_id, "status": "recorded"}
