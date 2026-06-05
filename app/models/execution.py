from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Float, JSON
from sqlalchemy.orm import relationship
import enum

from app.core.database import Base


class ExecutionStatus(str, enum.Enum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    PROPERTY_DISCOVERY = "property_discovery"
    ASSET_FROZEN = "asset_frozen"
    AUCTION = "auction"
    DISTRIBUTION = "distribution"
    COMPLETED = "completed"
    TERMINATED = "terminated"
    SUSPENDED = "suspended"
    OVERDUE = "overdue"
    ESCALATED = "escalated"


class PropertyType(str, enum.Enum):
    BANK_ACCOUNT = "bank_account"
    REAL_ESTATE = "real_estate"
    VEHICLE = "vehicle"
    SECURITIES = "securities"
    EQUITY = "equity"
    INTELLECTUAL_PROPERTY = "intellectual_property"
    MACHINERY = "machinery"
    INVENTORY = "inventory"
    RECEIVABLES = "receivables"
    OTHER = "other"


class ExecutionTask(Base):
    __tablename__ = "execution_tasks"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False, index=True)
    execution_number = Column(String(50), unique=True, index=True, nullable=False)
    status = Column(String(20), default="pending", index=True)
    
    application_date = Column(DateTime, default=datetime.utcnow)
    applicant = Column(JSON)
    respondent = Column(JSON)
    
    judgment_amount = Column(Float)
    executed_amount = Column(Float, default=0.0)
    remaining_amount = Column(Float)
    interest_amount = Column(Float, default=0.0)
    court_fees = Column(Float, default=0.0)
    execution_fees = Column(Float, default=0.0)
    
    judge_id = Column(Integer, ForeignKey("judges.id"), index=True)
    assigned_by = Column(Integer, ForeignKey("users.id"))
    assigned_at = Column(DateTime)
    assignment_reason = Column(Text)
    
    priority = Column(String(20), default="normal")
    region = Column(String(100))
    difficulty_score = Column(Float, default=0.0)
    
    deadline = Column(DateTime)
    start_date = Column(DateTime)
    completed_date = Column(DateTime)
    actual_days = Column(Integer)
    is_overdue = Column(Boolean, default=False)
    overdue_days = Column(Integer, default=0)
    
    is_escalated = Column(Boolean, default=False)
    escalated_at = Column(DateTime)
    escalated_to = Column(Integer, ForeignKey("users.id"))
    escalation_reason = Column(Text)
    
    execution_measures = Column(JSON)
    obstacles = Column(JSON)
    notes = Column(Text)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    case = relationship("Case", back_populates="execution_tasks")
    judge = relationship("Judge", back_populates="execution_tasks")
    property_clues = relationship("PropertyClue", back_populates="execution_task", cascade="all, delete-orphan")
    execution_actions = relationship("ExecutionAction", back_populates="execution_task", cascade="all, delete-orphan")
    status_histories = relationship("ExecutionStatusHistory", back_populates="execution_task", cascade="all, delete-orphan")


class PropertyClue(Base):
    __tablename__ = "property_clues"

    id = Column(Integer, primary_key=True, index=True)
    execution_task_id = Column(Integer, ForeignKey("execution_tasks.id"), nullable=False, index=True)
    property_type = Column(String(50), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text)
    
    owner_name = Column(String(100))
    owner_id_card = Column(String(18))
    
    bank_name = Column(String(100))
    bank_account = Column(String(50))
    branch = Column(String(100))
    estimated_balance = Column(Float)
    
    property_address = Column(String(500))
    property_certificate = Column(String(50))
    property_area = Column(Float)
    property_value = Column(Float)
    is_mortgaged = Column(Boolean, default=False)
    mortgagee = Column(String(100))
    
    vehicle_plate = Column(String(20))
    vehicle_type = Column(String(100))
    vehicle_value = Column(Float)
    
    securities_account = Column(String(50))
    securities_type = Column(String(50))
    estimated_value = Column(Float)
    
    region = Column(String(100), index=True)
    verification_status = Column(String(20), default="pending")
    verified_by = Column(Integer, ForeignKey("users.id"))
    verified_at = Column(DateTime)
    verification_notes = Column(Text)
    
    is_valid = Column(Boolean, default=True)
    priority = Column(Integer, default=1)
    
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    execution_task = relationship("ExecutionTask", back_populates="property_clues")
    execution_actions = relationship("ExecutionAction", back_populates="property_clue")


class ExecutionAction(Base):
    __tablename__ = "execution_actions"

    id = Column(Integer, primary_key=True, index=True)
    execution_task_id = Column(Integer, ForeignKey("execution_tasks.id"), nullable=False, index=True)
    property_clue_id = Column(Integer, ForeignKey("property_clues.id"))
    action_type = Column(String(50), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text)
    
    action_date = Column(DateTime, default=datetime.utcnow)
    completed_date = Column(DateTime)
    status = Column(String(20), default="pending")
    
    amount_involved = Column(Float)
    recovered_amount = Column(Float, default=0.0)
    
    executed_by = Column(Integer, ForeignKey("users.id"))
    result = Column(Text)
    documents = Column(JSON)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    execution_task = relationship("ExecutionTask", back_populates="execution_actions")
    property_clue = relationship("PropertyClue", back_populates="execution_actions")


class ExecutionStatusHistory(Base):
    __tablename__ = "execution_status_histories"

    id = Column(Integer, primary_key=True, index=True)
    execution_task_id = Column(Integer, ForeignKey("execution_tasks.id"), nullable=False)
    old_status = Column(String(20))
    new_status = Column(String(20), nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id"))
    changed_at = Column(DateTime, default=datetime.utcnow)
    remarks = Column(Text)
    notification_sent = Column(Boolean, default=False)

    execution_task = relationship("ExecutionTask", back_populates="status_histories")
