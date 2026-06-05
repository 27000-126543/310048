from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Float, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import ARRAY

from app.core.database import Base


class Role(Base):
    __tablename__ = "roles"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), unique=True, nullable=False, index=True)
    display_name = Column(String(100), nullable=False)
    description = Column(Text)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    users = relationship("UserRole", back_populates="role")
    permissions = relationship("RolePermission", back_populates="role")


class RolePermission(Base):
    __tablename__ = "role_permissions"

    id = Column(Integer, primary_key=True, index=True)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    permission = Column(String(100), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    role = relationship("Role", back_populates="permissions")


class Department(Base):
    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    code = Column(String(20), unique=True, index=True)
    parent_id = Column(Integer, ForeignKey("departments.id"))
    description = Column(Text)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    parent = relationship("Department", remote_side=[id], backref="children")
    judges = relationship("Judge", back_populates="department")


class Judge(Base):
    __tablename__ = "judges"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    employee_number = Column(String(20), unique=True, index=True, nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    position = Column(String(100))
    rank = Column(String(50))
    specialties = Column(ARRAY(String))
    case_types = Column(ARRAY(String))
    allocation_weight = Column(Float, default=1.0)
    historical_case_count = Column(Integer, default=0)
    average_closure_days = Column(Float, default=90.0)
    appeal_reversal_rate = Column(Float, default=0.0)
    mediation_rate = Column(Float, default=0.0)
    current_load = Column(Integer, default=0)
    max_load = Column(Integer, default=30)
    performance_score = Column(Float, default=80.0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="judge_profile")
    department = relationship("Department", back_populates="judges")
    assigned_cases = relationship("Case", back_populates="judge")
    execution_tasks = relationship("ExecutionTask", back_populates="judge")
    calendar_events = relationship("CalendarEvent", back_populates="judge")
    performance_records = relationship("JudgePerformance", back_populates="judge")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    phone = Column(String(20), unique=True, index=True)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(100), nullable=False)
    id_card = Column(String(18), unique=True, index=True)
    avatar = Column(String(255))
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    last_login_at = Column(DateTime)
    last_login_ip = Column(String(50))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    judge_profile = relationship("Judge", back_populates="user", uselist=False)
    roles = relationship("UserRole", foreign_keys="UserRole.user_id", back_populates="user")
    created_cases = relationship("Case", foreign_keys="Case.created_by", back_populates="creator")
    notifications = relationship("Notification", foreign_keys="Notification.user_id", back_populates="user")
    push_subscriptions = relationship("PushSubscription", back_populates="user")

    @property
    def role_names(self):
        return [ur.role.name for ur in self.roles]


class UserRole(Base):
    __tablename__ = "user_roles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    assigned_at = Column(DateTime, default=datetime.utcnow)
    assigned_by = Column(Integer, ForeignKey("users.id"))

    user = relationship("User", foreign_keys="UserRole.user_id", back_populates="roles")
    role = relationship("Role")


class JudgePerformance(Base):
    __tablename__ = "judge_performances"

    id = Column(Integer, primary_key=True, index=True)
    judge_id = Column(Integer, ForeignKey("judges.id"), nullable=False)
    period_type = Column(String(20), nullable=False)
    period_start = Column(DateTime, nullable=False)
    period_end = Column(DateTime, nullable=False)
    total_cases = Column(Integer, default=0)
    closed_cases = Column(Integer, default=0)
    closure_rate = Column(Float, default=0.0)
    within_limit_rate = Column(Float, default=0.0)
    mediation_rate = Column(Float, default=0.0)
    average_days = Column(Float, default=0.0)
    appeal_count = Column(Integer, default=0)
    appeal_reversal_count = Column(Integer, default=0)
    appeal_reversal_rate = Column(Float, default=0.0)
    case_backlog = Column(Integer, default=0)
    backlog_ratio = Column(Float, default=0.0)
    department_avg_backlog = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)

    judge = relationship("Judge", back_populates="performance_records")
