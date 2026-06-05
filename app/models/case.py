from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Float, JSON, Date, Enum
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import ARRAY, UUID
import enum

from app.core.database import Base


class CaseType(str, enum.Enum):
    CIVIL = "civil"
    CRIMINAL = "criminal"
    ADMINISTRATIVE = "administrative"
    COMMERCIAL = "commercial"
    INTELLECTUAL_PROPERTY = "intellectual_property"
    LABOR = "labor"
    MARRIAGE_FAMILY = "marriage_family"
    PROPERTY = "property"
    CONTRACT = "contract"
    TORT = "tort"
    OTHER = "other"


class CaseStatus(str, enum.Enum):
    PENDING_REVIEW = "pending_review"
    ACCEPTED = "accepted"
    ASSIGNED = "assigned"
    EVIDENCE_SUBMITTED = "evidence_submitted"
    EVIDENCE_REVIEWED = "evidence_reviewed"
    SCHEDULED = "scheduled"
    IN_HEARING = "in_hearing"
    HEARING_COMPLETED = "hearing_completed"
    JUDGMENT_DRAFT = "judgment_draft"
    JUDGMENT_REVIEW = "judgment_review"
    JUDGMENT_PRONOUNCED = "judgment_pronounced"
    APPEAL_PERIOD = "appeal_period"
    EFFECTIVE = "effective"
    EXECUTION = "execution"
    CLOSED = "closed"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class CasePriority(str, enum.Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"
    EMERGENCY = "emergency"


class CaseComplexity(str, enum.Enum):
    SIMPLE = "simple"
    STANDARD = "standard"
    COMPLEX = "complex"
    VERY_COMPLEX = "very_complex"


class CaseRiskLevel(str, enum.Enum):
    NORMAL = "normal"
    ATTENTION = "attention"
    HIGH_RISK = "high_risk"
    SENSITIVE = "sensitive"


class Case(Base):
    __tablename__ = "cases"

    id = Column(Integer, primary_key=True, index=True)
    case_number = Column(String(50), unique=True, index=True, nullable=False)
    title = Column(String(255), nullable=False)
    case_type = Column(Enum(CaseType), index=True, nullable=False)
    status = Column(Enum(CaseStatus), default=CaseStatus.PENDING_REVIEW, index=True)
    priority = Column(Enum(CasePriority), default=CasePriority.NORMAL, index=True)
    complexity = Column(Enum(CaseComplexity), default=CaseComplexity.STANDARD)
    risk_level = Column(Enum(CaseRiskLevel), default=CaseRiskLevel.NORMAL, index=True)
    
    description = Column(Text)
    keywords = Column(ARRAY(String))
    case_facts = Column(Text)
    legal_claims = Column(JSON)
    
    complexity_score = Column(Float, default=0.0)
    urgency_score = Column(Float, default=0.0)
    risk_score = Column(Float, default=0.0)
    sensitivity_flags = Column(JSON)
    
    plaintiff = Column(JSON)
    defendant = Column(JSON)
    third_parties = Column(JSON)
    attorneys = Column(JSON)
    prosecutors = Column(JSON)
    
    filing_date = Column(DateTime, default=datetime.utcnow)
    acceptance_date = Column(DateTime)
    estimated_days = Column(Integer)
    actual_days = Column(Integer)
    deadline = Column(DateTime)
    
    judge_id = Column(Integer, ForeignKey("judges.id"))
    assigned_by = Column(Integer, ForeignKey("users.id"))
    assigned_at = Column(DateTime)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    appeal_count = Column(Integer, default=0)
    is_appealed = Column(Boolean, default=False)
    appeal_result = Column(String(100))
    
    pronouncement_date = Column(DateTime)
    effective_date = Column(DateTime)
    closed_date = Column(DateTime)
    
    need_leader_review = Column(Boolean, default=False)
    leader_reviewed = Column(Boolean, default=False)
    leader_reviewed_by = Column(Integer, ForeignKey("users.id"))
    leader_reviewed_at = Column(DateTime)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    judge = relationship("Judge", back_populates="assigned_cases")
    creator = relationship("User", foreign_keys="Case.created_by", back_populates="created_cases")
    evidences = relationship("Evidence", back_populates="case", cascade="all, delete-orphan")
    hearings = relationship("Hearing", back_populates="case", cascade="all, delete-orphan")
    court_records = relationship("CourtRecord", back_populates="case", cascade="all, delete-orphan")
    judgments = relationship("Judgment", back_populates="case", cascade="all, delete-orphan")
    execution_tasks = relationship("ExecutionTask", back_populates="case", cascade="all, delete-orphan")
    status_histories = relationship("CaseStatusHistory", back_populates="case", cascade="all, delete-orphan")
    related_cases = relationship("RelatedCase", foreign_keys="RelatedCase.case_id", back_populates="case")
    risk_alerts = relationship("RiskAlert", back_populates="case")


class CaseStatusHistory(Base):
    __tablename__ = "case_status_histories"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False)
    old_status = Column(Enum(CaseStatus))
    new_status = Column(Enum(CaseStatus), nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id"))
    changed_at = Column(DateTime, default=datetime.utcnow)
    remarks = Column(Text)

    case = relationship("Case", back_populates="status_histories")


class RelatedCase(Base):
    __tablename__ = "related_cases"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False)
    related_case_id = Column(Integer, ForeignKey("cases.id"), nullable=False)
    relation_type = Column(String(50), nullable=False)
    similarity_score = Column(Float)
    created_at = Column(DateTime, default=datetime.utcnow)

    case = relationship("Case", foreign_keys=[case_id], back_populates="related_cases")
    related_case = relationship("Case", foreign_keys=[related_case_id])


class CalendarEvent(Base):
    __tablename__ = "calendar_events"

    id = Column(Integer, primary_key=True, index=True)
    judge_id = Column(Integer, ForeignKey("judges.id"), nullable=False)
    event_type = Column(String(50), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text)
    start_time = Column(DateTime, nullable=False, index=True)
    end_time = Column(DateTime, nullable=False, index=True)
    is_recurring = Column(Boolean, default=False)
    recurring_rule = Column(String(100))
    location = Column(String(255))
    attendees = Column(JSON)
    case_id = Column(Integer, ForeignKey("cases.id"))
    status = Column(String(20), default="confirmed")
    created_at = Column(DateTime, default=datetime.utcnow)

    judge = relationship("Judge", back_populates="calendar_events")


class RiskAlert(Base):
    __tablename__ = "risk_alerts"

    id = Column(Integer, primary_key=True, index=True)
    alert_type = Column(String(50), nullable=False, index=True)
    alert_level = Column(String(20), nullable=False)
    case_id = Column(Integer, ForeignKey("cases.id"))
    judge_id = Column(Integer, ForeignKey("judges.id"))
    department_id = Column(Integer, ForeignKey("departments.id"))
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    data = Column(JSON)
    threshold_value = Column(Float)
    actual_value = Column(Float)
    is_resolved = Column(Boolean, default=False)
    resolved_at = Column(DateTime)
    resolved_by = Column(Integer, ForeignKey("users.id"))
    resolution_notes = Column(Text)
    suggestions = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    case = relationship("Case", back_populates="risk_alerts")
    judge = relationship("Judge")
    resolved_by_user = relationship("User", foreign_keys=[resolved_by])
