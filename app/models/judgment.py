from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Date, ForeignKey, Text, Float, JSON
from sqlalchemy.orm import relationship
import enum

from app.core.database import Base


class JudgmentStatus(str, enum.Enum):
    DRAFT = "draft"
    QUALITY_CHECK = "quality_check"
    REVIEW = "review"
    SENIOR_REVIEW = "senior_review"
    APPROVED = "approved"
    PRONOUNCED = "pronounced"
    EFFECTIVE = "effective"
    AMENDED = "amended"


class Judgment(Base):
    __tablename__ = "judgments"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False, unique=True, index=True)
    judgment_number = Column(String(50), unique=True, index=True)
    title = Column(String(255), nullable=False)
    status = Column(String(20), default="draft", index=True)
    
    main_text = Column(Text)
    case_summary = Column(Text)
    facts_found = Column(Text)
    reasons = Column(Text)
    decision = Column(Text)
    disposition = Column(JSON)
    
    cited_laws = Column(JSON)
    cited_case_references = Column(JSON)
    similar_cases = Column(JSON)
    
    laws_validation_result = Column(JSON)
    laws_valid_count = Column(Integer, default=0)
    laws_invalid_count = Column(Integer, default=0)
    laws_expired = Column(JSON)
    
    case_consistency_result = Column(JSON)
    deviation_score = Column(Float, default=0.0)
    needs_senior_review = Column(Boolean, default=False)
    senior_review_reason = Column(Text)
    
    drafted_by = Column(Integer, ForeignKey("users.id"))
    drafted_at = Column(DateTime)
    
    quality_checked_by = Column(Integer, ForeignKey("users.id"))
    quality_checked_at = Column(DateTime)
    quality_check_result = Column(JSON)
    quality_issues = Column(JSON)
    
    reviewed_by = Column(Integer, ForeignKey("users.id"))
    reviewed_at = Column(DateTime)
    review_comments = Column(Text)
    
    senior_reviewed_by = Column(Integer, ForeignKey("users.id"))
    senior_reviewed_at = Column(DateTime)
    senior_review_comments = Column(Text)
    
    approved_by = Column(Integer, ForeignKey("users.id"))
    approved_at = Column(DateTime)
    
    pronounced_date = Column(DateTime)
    effective_date = Column(DateTime)
    
    version = Column(Integer, default=1)
    is_public = Column(Boolean, default=True)
    redacted_version = Column(Text)
    
    document_path = Column(String(500))
    signature_images = Column(JSON)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    case = relationship("Case", back_populates="judgments")
    quality_reviews = relationship("JudgmentQualityReview", back_populates="judgment", cascade="all, delete-orphan")


class JudgmentQualityReview(Base):
    __tablename__ = "judgment_quality_reviews"

    id = Column(Integer, primary_key=True, index=True)
    judgment_id = Column(Integer, ForeignKey("judgments.id"), nullable=False)
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    review_type = Column(String(50), nullable=False)
    reviewed_at = Column(DateTime, default=datetime.utcnow)
    
    format_score = Column(Float, default=0.0)
    law_accuracy_score = Column(Float, default=0.0)
    logic_score = Column(Float, default=0.0)
    reasoning_score = Column(Float, default=0.0)
    overall_score = Column(Float, default=0.0)
    
    issues_found = Column(JSON)
    suggestions = Column(Text)
    is_approved = Column(Boolean, default=False)
    
    created_at = Column(DateTime, default=datetime.utcnow)

    judgment = relationship("Judgment", back_populates="quality_reviews")


class LegalReference(Base):
    __tablename__ = "legal_references"

    id = Column(Integer, primary_key=True, index=True)
    reference_type = Column(String(50), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    reference_number = Column(String(100), unique=True, index=True)
    issuing_authority = Column(String(200))
    issue_date = Column(Date)
    effective_date = Column(Date)
    expiry_date = Column(Date)
    is_valid = Column(Boolean, default=True, index=True)
    status = Column(String(50))
    category = Column(String(100), index=True)
    subcategory = Column(String(100))
    content = Column(Text)
    summary = Column(Text)
    keywords = Column(JSON)
    related_references = Column(JSON)
    amendments = Column(JSON)
    official_url = Column(String(500))
    version = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CasePrecedent(Base):
    __tablename__ = "case_precedents"

    id = Column(Integer, primary_key=True, index=True)
    case_number = Column(String(50), unique=True, index=True, nullable=False)
    title = Column(String(255), nullable=False)
    case_type = Column(String(50), index=True)
    court_level = Column(String(50))
    court_name = Column(String(200))
    judgment_date = Column(Date)
    is_guidance_case = Column(Boolean, default=False, index=True)
    is_typical_case = Column(Boolean, default=False)
    keywords = Column(JSON)
    legal_issues = Column(JSON)
    facts = Column(Text)
    judgment_summary = Column(Text)
    decision_direction = Column(String(50))
    damages_amount = Column(Float)
    sentence = Column(String(200))
    cited_laws = Column(JSON)
    analysis = Column(Text)
    full_text_url = Column(String(500))
    embedding = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow)
