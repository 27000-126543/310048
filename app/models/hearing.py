from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Float, JSON
from sqlalchemy.orm import relationship
import enum

from app.core.database import Base


class HearingStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    CONFIRMED = "confirmed"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    RESCHEDULED = "rescheduled"
    POSTPONED = "postponed"


class CourtroomStatus(str, enum.Enum):
    AVAILABLE = "available"
    OCCUPIED = "occupied"
    MAINTENANCE = "maintenance"
    RESERVED = "reserved"


class Courtroom(Base):
    __tablename__ = "courtrooms"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    code = Column(String(20), unique=True, index=True, nullable=False)
    building = Column(String(100))
    floor = Column(String(20))
    capacity = Column(Integer, default=20)
    has_recording = Column(Boolean, default=True)
    has_live_broadcast = Column(Boolean, default=False)
    has_video_conference = Column(Boolean, default=False)
    equipment = Column(JSON)
    status = Column(String(20), default="available", index=True)
    description = Column(Text)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    hearings = relationship("Hearing", back_populates="courtroom")
    bookings = relationship("CourtroomBooking", back_populates="courtroom")


class CourtroomBooking(Base):
    __tablename__ = "courtroom_bookings"

    id = Column(Integer, primary_key=True, index=True)
    courtroom_id = Column(Integer, ForeignKey("courtrooms.id"), nullable=False)
    hearing_id = Column(Integer, ForeignKey("hearings.id"))
    booking_type = Column(String(50), nullable=False)
    title = Column(String(255), nullable=False)
    start_time = Column(DateTime, nullable=False, index=True)
    end_time = Column(DateTime, nullable=False, index=True)
    booked_by = Column(Integer, ForeignKey("users.id"))
    is_recurring = Column(Boolean, default=False)
    status = Column(String(20), default="confirmed")
    created_at = Column(DateTime, default=datetime.utcnow)

    courtroom = relationship("Courtroom", back_populates="bookings")
    hearing = relationship("Hearing", back_populates="booking")


class Hearing(Base):
    __tablename__ = "hearings"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False, index=True)
    hearing_number = Column(String(50), unique=True, index=True)
    hearing_type = Column(String(50), nullable=False)
    status = Column(String(20), default="scheduled", index=True)
    
    courtroom_id = Column(Integer, ForeignKey("courtrooms.id"))
    start_time = Column(DateTime, nullable=False, index=True)
    end_time = Column(DateTime, nullable=False)
    duration_minutes = Column(Integer)
    
    judge_id = Column(Integer, ForeignKey("judges.id"))
    prosecutors = Column(JSON)
    defense_attorneys = Column(JSON)
    parties = Column(JSON)
    witnesses = Column(JSON)
    experts = Column(JSON)
    other_attendees = Column(JSON)
    
    has_conflicts = Column(Boolean, default=False)
    conflict_details = Column(JSON)
    negotiation_status = Column(String(20))
    negotiation_notes = Column(Text)
    
    agenda = Column(JSON)
    preparation_notes = Column(Text)
    
    is_public = Column(Boolean, default=True)
    restriction_reason = Column(String(255))
    
    recording_url = Column(String(500))
    live_broadcast_url = Column(String(500))
    
    actual_start_time = Column(DateTime)
    actual_end_time = Column(DateTime)
    presiding_judge = Column(String(100))
    collegial_panel = Column(JSON)
    clerk = Column(String(100))
    
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    case = relationship("Case", back_populates="hearings")
    courtroom = relationship("Courtroom", back_populates="hearings")
    booking = relationship("CourtroomBooking", back_populates="hearing", uselist=False)
    court_records = relationship("CourtRecord", back_populates="hearing", cascade="all, delete-orphan")
    negotiation_messages = relationship("HearingNegotiation", back_populates="hearing", cascade="all, delete-orphan")


class HearingNegotiation(Base):
    __tablename__ = "hearing_negotiations"

    id = Column(Integer, primary_key=True, index=True)
    hearing_id = Column(Integer, ForeignKey("hearings.id"), nullable=False)
    sender_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    recipient_ids = Column(JSON)
    message = Column(Text, nullable=False)
    proposed_times = Column(JSON)
    response_deadline = Column(DateTime)
    status = Column(String(20), default="pending")
    response = Column(Text)
    responded_at = Column(DateTime)
    responded_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)

    hearing = relationship("Hearing", back_populates="negotiation_messages")


class CourtRecord(Base):
    __tablename__ = "court_records"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=False, index=True)
    hearing_id = Column(Integer, ForeignKey("hearings.id"), nullable=False, index=True)
    record_type = Column(String(50), nullable=False)
    status = Column(String(20), default="draft", index=True)
    
    asr_text = Column(Text)
    asr_confidence = Column(Float, default=0.0)
    asr_segments = Column(JSON)
    
    manual_transcript = Column(Text)
    transcript_edited_by = Column(Integer, ForeignKey("users.id"))
    transcript_edited_at = Column(DateTime)
    
    comparison_result = Column(JSON)
    difference_count = Column(Integer, default=0)
    differences = Column(JSON)
    needs_review = Column(Boolean, default=False)
    reviewed_by = Column(Integer, ForeignKey("users.id"))
    reviewed_at = Column(DateTime)
    review_notes = Column(Text)
    
    final_transcript = Column(Text)
    finalized_by = Column(Integer, ForeignKey("users.id"))
    finalized_at = Column(DateTime)
    
    audio_file_path = Column(String(500))
    audio_duration_seconds = Column(Integer)
    recording_start_time = Column(DateTime)
    recording_end_time = Column(DateTime)
    
    participants = Column(JSON)
    speaker_segments = Column(JSON)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    extra_data = Column(JSON, default={})

    case = relationship("Case", back_populates="court_records")
    hearing = relationship("Hearing", back_populates="court_records")
    review_logs = relationship("CourtRecordReviewLog", back_populates="court_record", cascade="all, delete-orphan")


class CourtRecordReviewLog(Base):
    __tablename__ = "court_record_review_logs"

    id = Column(Integer, primary_key=True, index=True)
    court_record_id = Column(Integer, ForeignKey("court_records.id"), nullable=False)
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    reviewed_at = Column(DateTime, default=datetime.utcnow)
    review_action = Column(String(50), nullable=False)
    review_notes = Column(Text)
    changes_made = Column(JSON)

    court_record = relationship("CourtRecord", back_populates="review_logs")
