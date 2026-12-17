"""Every model, imported once so Alembic autogenerate sees all tables. Add each new module here."""

from app.db.base import Base
from app.modules.activity.models import ActivityEvent
from app.modules.ai.models import AiCall
from app.modules.audit.models import AuditLog
from app.modules.auth.models import AuthToken, Session, User
from app.modules.channels.models import Channel
from app.modules.conversations.models import Conversation, Message
from app.modules.dashboard.models import DashboardLayout, DashboardSetting
from app.modules.data_deletion.models import DataDeletionRequest
from app.modules.digests.models import DigestSubscription
from app.modules.extension_workers.models import ChatContext, ExtensionWorker, FormAssignment
from app.modules.findings.models import Finding, FindingCodeCounter
from app.modules.forms.models import Form, FormTemplate, FormTemplateSector, FormVersion, Project
from app.modules.join_codes.models import JoinCode
from app.modules.members.models import MemberInvite
from app.modules.reference_data.models import ReferenceData
from app.modules.reports.models import (
    Report,
    ReportApproval,
    ReportAssignment,
    ReportCodeCounter,
    ReportCorrection,
    ReportExport,
    ReportExportSchedule,
    ReportPhoto,
    ReportValue,
)
from app.modules.subjects.models import Subject
from app.modules.webhooks.models import Webhook, WebhookDelivery
from app.modules.workspaces.models import Member, Workspace

__all__ = [
    "ActivityEvent",
    "AiCall",
    "AuditLog",
    "AuthToken",
    "Base",
    "Channel",
    "ChatContext",
    "Conversation",
    "DashboardLayout",
    "DashboardSetting",
    "DataDeletionRequest",
    "DigestSubscription",
    "ExtensionWorker",
    "Finding",
    "FindingCodeCounter",
    "Form",
    "FormAssignment",
    "FormTemplate",
    "FormTemplateSector",
    "FormVersion",
    "JoinCode",
    "Member",
    "MemberInvite",
    "Message",
    "Project",
    "ReferenceData",
    "Report",
    "ReportApproval",
    "ReportAssignment",
    "ReportCodeCounter",
    "ReportCorrection",
    "ReportExport",
    "ReportExportSchedule",
    "ReportPhoto",
    "ReportValue",
    "Session",
    "Subject",
    "User",
    "Webhook",
    "WebhookDelivery",
    "Workspace",
]
