"""Domain model registry. Importing this package loads every table into metadata."""

from app.models.assets import (
    Asset,
    AssetDataRelationship,
    AssetHealthObservation,
    AssetOwner,
    AssetSoftware,
    AssetType,
    DataAsset,
    SoftwareProduct,
)
from app.models.attack_catalog import (
    AttackCatalogTactic,
    AttackCatalogTacticLink,
    AttackCatalogTechnique,
    AttackRelease,
)
from app.models.audit import AuditEvent
from app.models.auth import AuthSession, UserCredential
from app.models.base import Base
from app.models.cyber_range import (
    LabScenario,
    LabScenarioAttackMapping,
    LabScenarioDetection,
    LabScenarioSystem,
    LabSystem,
    LabSystemRelationship,
    LabZone,
)
from app.models.dataset import Dataset, DatasetExperiment, DatasetFile, DatasetVersion
from app.models.detection import (
    AttackTechnique,
    Detection,
    DetectionAttackMapping,
    DetectionVersion,
    ValidationRun,
)
from app.models.evidence import Evidence, EvidenceControlLink, EvidenceObject, EvidenceRiskLink
from app.models.grc import (
    Control,
    ControlImplementation,
    ControlMapping,
    ControlTest,
    Framework,
    FrameworkVersion,
)
from app.models.identity import (
    AccessEntitlement,
    AccessReview,
    AccessReviewFinding,
    Permission,
    Role,
    User,
    UserRole,
)
from app.models.incident import (
    Incident,
    IncidentEvent,
    IncidentEvidence,
    IncidentIndicator,
    IncidentTask,
)
from app.models.integration import Integration, IntegrationSyncRun, LocalAlertCheckpoint, LocalFindingCheckpoint, SyncJob, SyncState
from app.models.intelligence_sync import IntelligenceSyncRun
from app.models.local_workflows import LocalAccessRequest, LocalCaseContext, LocalControlTrace, LocalControlTarget
from app.models.local_security import LocalNetworkEvent, LocalOsvReference, LocalRuleValidation, LocalSnapshotImport
from app.models.organization import BusinessProcess, Department, Organization
from app.models.policy import Policy, PolicyAcknowledgement, PolicyControlMapping, PolicyVersion
from app.models.preferences import UserPreferences
from app.models.report import ReportDefinition
from app.models.risk import Risk, RiskAssessment, RiskControlMapping, RiskReview, RiskTreatment
from app.models.soc import AlertReference, Investigation
from app.models.threat_intel import ThreatAdvisory, ThreatIndicator, ThreatIntelSource
from app.models.vendor import Vendor, VendorAssessment, VendorFinding, VendorService
from app.models.vulnerability import (
    AssetVulnerability,
    CveRecord,
    EpssSnapshot,
    KevRecord,
    RemediationTask,
    SsvcAssessment,
    Vulnerability,
    VulnerabilityException,
)

__all__ = [
    "LocalNetworkEvent",
    "LocalOsvReference",
    "LocalRuleValidation",
    "LocalSnapshotImport",
    "LocalAccessRequest",
    "LocalCaseContext",
    "LocalControlTrace",
    "LocalControlTarget",
    "AccessEntitlement",
    "AccessReview",
    "AccessReviewFinding",
    "AlertReference",
    "AuthSession",
    "Asset",
    "AssetDataRelationship",
    "AssetHealthObservation",
    "AssetOwner",
    "AssetSoftware",
    "AssetType",
    "AssetVulnerability",
    "AttackCatalogTactic",
    "AttackCatalogTacticLink",
    "AttackCatalogTechnique",
    "AttackRelease",
    "AttackTechnique",
    "AuditEvent",
    "Base",
    "BusinessProcess",
    "Control",
    "ControlImplementation",
    "ControlMapping",
    "ControlTest",
    "CveRecord",
    "DataAsset",
    "Dataset",
    "DatasetExperiment",
    "DatasetFile",
    "DatasetVersion",
    "Department",
    "Detection",
    "DetectionAttackMapping",
    "DetectionVersion",
    "EpssSnapshot",
    "Evidence",
    "EvidenceControlLink",
    "EvidenceObject",
    "EvidenceRiskLink",
    "Framework",
    "FrameworkVersion",
    "Incident",
    "IncidentEvent",
    "IncidentEvidence",
    "IncidentIndicator",
    "IncidentTask",
    "IntelligenceSyncRun",
    "Integration",
    "IntegrationSyncRun",
    "LocalAlertCheckpoint",
    "LocalFindingCheckpoint",
    "Investigation",
    "KevRecord",
    "LabScenario",
    "LabScenarioAttackMapping",
    "LabScenarioDetection",
    "LabScenarioSystem",
    "LabSystem",
    "LabSystemRelationship",
    "LabZone",
    "Organization",
    "Permission",
    "Policy",
    "PolicyAcknowledgement",
    "PolicyControlMapping",
    "PolicyVersion",
    "RemediationTask",
    "ReportDefinition",
    "Risk",
    "RiskAssessment",
    "RiskControlMapping",
    "RiskReview",
    "RiskTreatment",
    "Role",
    "SoftwareProduct",
    "SsvcAssessment",
    "SyncJob",
    "SyncState",
    "ThreatAdvisory",
    "ThreatIndicator",
    "ThreatIntelSource",
    "User",
    "UserCredential",
    "UserPreferences",
    "UserRole",
    "ValidationRun",
    "Vendor",
    "VendorAssessment",
    "VendorFinding",
    "VendorService",
    "Vulnerability",
    "VulnerabilityException",
]

