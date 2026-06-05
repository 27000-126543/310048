from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, JSON
from sqlalchemy.orm import relationship
import enum

from app.core.database import Base


class NotificationType(str, enum.Enum):
    CASE_STATUS = "case_status"
    CASE_ASSIGNED = "case_assigned"
    EVIDENCE_REVIEW = "evidence_review"
    EVIDENCE_REJECTED = "evidence_rejected"
    HEARING_SCHEDULED = "hearing_scheduled"
    HEARING_REMINDER = "hearing_reminder"
    HEARING_CONFLICT = "hearing_conflict"
    COURT_RECORD_REVIEW = "court_record_review"
    JUDGMENT_REVIEW = "judgment_review"
    JUDGMENT_DEVIATION = "judgment_deviation"
    EXECUTION_TASK = "execution_task"
    EXECUTION_OVERDUE = "execution_overdue"
    RISK_ALERT = "risk_alert"
    DEADLINE_REMINDER = "deadline_reminder"
    SYSTEM = "system"


class NotificationChannel(str, enum.Enum):
    IN_APP = "in_app"
    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"
    WEBSOCKET = "websocket"


class NotificationPriority(str, enum.Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    notification_type = Column(String(50), nullable=False, index=True)
    priority = Column(String(20), default="normal")
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    
    case_id = Column(Integer, ForeignKey("cases.id"), index=True)
    hearing_id = Column(Integer, ForeignKey("hearings.id"))
    execution_task_id = Column(Integer, ForeignKey("execution_tasks.id"))
    evidence_id = Column(Integer, ForeignKey("evidences.id"))
    
    data = Column(JSON)
    action_url = Column(String(500))
    action_text = Column(String(100))
    
    is_read = Column(Boolean, default=False, index=True)
    read_at = Column(DateTime)
    
    channels = Column(JSON)
    sent_channels = Column(JSON)
    failed_channels = Column(JSON)
    
    scheduled_at = Column(DateTime)
    sent_at = Column(DateTime)
    
    sender_id = Column(Integer, ForeignKey("users.id"))
    sender_name = Column(String(100))
    
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    user = relationship("User", foreign_keys="Notification.user_id", back_populates="notifications")


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    endpoint = Column(String(500), nullable=False)
    p256dh = Column(String(200))
    auth = Column(String(100))
    device_type = Column(String(50))
    device_name = Column(String(100))
    user_agent = Column(String(500))
    is_active = Column(Boolean, default=True)
    last_used = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="push_subscriptions")


class NotificationTemplate(Base):
    __tablename__ = "notification_templates"

    id = Column(Integer, primary_key=True, index=True)
    template_code = Column(String(50), unique=True, index=True, nullable=False)
    notification_type = Column(String(50), nullable=False, index=True)
    channel = Column(String(20), nullable=False)
    language = Column(String(10), default="zh-CN")
    title_template = Column(String(500), nullable=False)
    content_template = Column(Text, nullable=False)
    variables = Column(JSON)
    priority = Column(String(20), default="normal")
    enabled_channels = Column(JSON)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MessageQueue(Base):
    __tablename__ = "message_queue"

    id = Column(Integer, primary_key=True, index=True)
    notification_id = Column(Integer, ForeignKey("notifications.id"))
    channel = Column(String(20), nullable=False, index=True)
    recipient = Column(String(255), nullable=False)
    subject = Column(String(500))
    content = Column(Text, nullable=False)
    priority = Column(String(20), default="normal")
    
    status = Column(String(20), default="pending", index=True)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    
    scheduled_at = Column(DateTime, default=datetime.utcnow)
    sent_at = Column(DateTime)
    error_message = Column(Text)
    
    response_data = Column(JSON)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
