from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Float, JSON
from sqlalchemy.orm import relationship
import enum

from app.core.database import Base


class ReportType(str, enum.Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"
    CUSTOM = "custom"


class QualityReport(Base):
    __tablename__ = "quality_reports"

    id = Column(Integer, primary_key=True, index=True)
    report_type = Column(String(20), nullable=False, index=True)
    report_date = Column(DateTime, nullable=False, index=True)
    period_start = Column(DateTime, nullable=False)
    period_end = Column(DateTime, nullable=False)
    
    generated_by = Column(Integer, ForeignKey("users.id"))
    generated_at = Column(DateTime, default=datetime.utcnow)
    
    summary = Column(JSON)
    by_judge = Column(JSON)
    by_case_type = Column(JSON)
    by_department = Column(JSON)
    
    total_cases_filed = Column(Integer, default=0)
    total_cases_accepted = Column(Integer, default=0)
    total_cases_closed = Column(Integer, default=0)
    total_cases_pending = Column(Integer, default=0)
    
    within_limit_closure_rate = Column(Float, default=0.0)
    average_closure_days = Column(Float, default=0.0)
    mediation_rate = Column(Float, default=0.0)
    appeal_rate = Column(Float, default=0.0)
    appeal_reversal_rate = Column(Float, default=0.0)
    
    judge_statistics = Column(JSON)
    case_type_statistics = Column(JSON)
    department_statistics = Column(JSON)
    
    case_backlog_distribution = Column(JSON)
    execution_completion_rate = Column(Float, default=0.0)
    
    quality_issues = Column(JSON)
    risk_alerts = Column(JSON)
    recommendations = Column(JSON)
    
    file_path = Column(String(500))
    is_archived = Column(Boolean, default=False)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    extra_data = Column(JSON, default={})


class ReportExport(Base):
    __tablename__ = "report_exports"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    report_id = Column(Integer, ForeignKey("quality_reports.id"))
    export_type = Column(String(50), nullable=False)
    export_format = Column(String(20), nullable=False)
    parameters = Column(JSON)
    
    status = Column(String(20), default="pending", index=True)
    file_path = Column(String(500))
    file_size = Column(Integer)
    
    requested_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    error_message = Column(Text)
    
    created_at = Column(DateTime, default=datetime.utcnow)


class KPI(Base):
    __tablename__ = "kpis"

    id = Column(Integer, primary_key=True, index=True)
    kpi_code = Column(String(50), unique=True, index=True, nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    category = Column(String(50), index=True)
    subcategory = Column(String(50))
    calculation_formula = Column(String(500))
    unit = Column(String(20))
    target_value = Column(Float)
    warning_threshold = Column(Float)
    data_source = Column(String(200))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class KPIData(Base):
    __tablename__ = "kpi_data"

    id = Column(Integer, primary_key=True, index=True)
    kpi_id = Column(Integer, ForeignKey("kpis.id"), nullable=False, index=True)
    period_type = Column(String(20), nullable=False, index=True)
    period_date = Column(DateTime, nullable=False, index=True)
    judge_id = Column(Integer, ForeignKey("judges.id"), index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), index=True)
    case_type = Column(String(50), index=True)
    
    actual_value = Column(Float, nullable=False)
    target_value = Column(Float)
    variance = Column(Float)
    variance_percentage = Column(Float)
    
    numerator = Column(Float)
    denominator = Column(Float)
    
    data_quality_score = Column(Float, default=1.0)
    calculated_at = Column(DateTime, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)
