import os
import sys
from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool, create_engine
from alembic import context

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

from app.core.config import settings
from app.core.database import Base

from app.models.user import User, Role, RolePermission, Department, Judge, UserRole, JudgePerformance
from app.models.case import Case, CaseStatusHistory, RelatedCase, CalendarEvent, RiskAlert
from app.models.evidence import Evidence, EvidenceAuditLog, EvidenceTemplate
from app.models.hearing import Hearing, Courtroom, CourtroomBooking, HearingNegotiation, CourtRecord, CourtRecordReviewLog
from app.models.judgment import Judgment, JudgmentQualityReview, LegalReference, CasePrecedent
from app.models.execution import ExecutionTask, PropertyClue, ExecutionAction, ExecutionStatusHistory
from app.models.report import QualityReport, ReportExport, KPI, KPIData
from app.models.notification import Notification, PushSubscription, NotificationTemplate, MessageQueue

config.set_main_option("sqlalchemy.url", settings.DATABASE_URL_SYNC)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(
        settings.DATABASE_URL_SYNC,
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
