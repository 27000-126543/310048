from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Float, JSON
from sqlalchemy.orm import relationship
import enum

from app.core.database import Base


class EvidenceStatus(str, enum.Enum):
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_CORRECTION = "needs_correction"
    CORRECTED = "corrected"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


class EvidenceType(str, enum.Enum):
    DOCUMENT = "document"
    PHYSICAL = "physical"
    AUDIO = "audio"
    VIDEO = "video"
    IMAGE = "image"
    TESTIMONY = "testimony"
    EXPERT_REPORT = "expert_report"
    RECORD = "record"
    OTHER = "other"


class Evidence(Base):
    __tablename__ = "evidences"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False, index=True)
    submission_number = Column(String(50), unique=True, index=True)
    evidence_type = Column(String(50), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text)
    
    file_name = Column(String(255))
    file_path = Column(String(500))
    file_size = Column(Integer)
    file_hash = Column(String(64))
    file_format = Column(String(50))
    mime_type = Column(String(100))
    
    submitter_id = Column(Integer, ForeignKey("users.id"))
    submitter_name = Column(String(100))
    submitter_role = Column(String(50))
    submitted_at = Column(DateTime, default=datetime.utcnow)
    
    status = Column(String(20), default="submitted", index=True)
    reviewed_by = Column(Integer, ForeignKey("users.id"))
    reviewed_at = Column(DateTime)
    
    format_valid = Column(Boolean)
    completeness_valid = Column(Boolean)
    compliance_valid = Column(Boolean)
    overall_score = Column(Float, default=0.0)
    
    validation_errors = Column(JSON)
    correction_requirements = Column(Text)
    correction_deadline = Column(DateTime)
    corrected_at = Column(DateTime)
    correction_count = Column(Integer, default=0)
    
    is_encrypted = Column(Boolean, default=False)
    encryption_key_id = Column(String(100))
    
    version = Column(Integer, default=1)
    parent_evidence_id = Column(Integer, ForeignKey("evidences.id"))
    
    admissibility = Column(String(20))
    admissibility_reason = Column(Text)
    admitted_at = Column(DateTime)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    case = relationship("Case", back_populates="evidences")
    versions = relationship("Evidence", backref="parent", remote_side=[id])
    audit_logs = relationship("EvidenceAuditLog", back_populates="evidence", cascade="all, delete-orphan")


class EvidenceAuditLog(Base):
    __tablename__ = "evidence_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    evidence_id = Column(Integer, ForeignKey("evidences.id"), nullable=False)
    action = Column(String(50), nullable=False)
    action_by = Column(Integer, ForeignKey("users.id"))
    action_at = Column(DateTime, default=datetime.utcnow)
    ip_address = Column(String(50))
    user_agent = Column(String(500))
    details = Column(JSON)
    remarks = Column(Text)

    evidence = relationship("Evidence", back_populates="audit_logs")


class EvidenceTemplate(Base):
    __tablename__ = "evidence_templates"

    id = Column(Integer, primary_key=True, index=True)
    case_type = Column(String(50), index=True)
    evidence_type = Column(String(50), index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    required_fields = Column(JSON)
    allowed_formats = Column(JSON)
    max_size_mb = Column(Integer, default=50)
    validation_rules = Column(JSON)
    example_file_path = Column(String(500))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
