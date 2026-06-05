from datetime import datetime, date
from typing import Optional, List, Dict, Any, Union
from enum import Enum
from pydantic import BaseModel, Field, validator, root_validator

from app.models.hearing import HearingStatus, CourtroomStatus
from app.models.case import CasePriority, CaseComplexity


class ParticipantType(str, Enum):
    JUDGE = "judge"
    PROSECUTOR = "prosecutor"
    DEFENSE_ATTORNEY = "defense_attorney"
    PARTY = "party"
    WITNESS = "witness"
    EXPERT = "expert"
    CLERK = "clerk"


class ParticipantInfo(BaseModel):
    id: Optional[int] = None
    name: str
    role: str
    type: ParticipantType
    phone: Optional[str] = None
    email: Optional[str] = None


class TimeSlot(BaseModel):
    start_time: datetime
    end_time: datetime

    @validator("end_time")
    def end_after_start(cls, v: datetime, values: Dict[str, Any]) -> datetime:
        if "start_time" in values and v <= values["start_time"]:
            raise ValueError("结束时间必须晚于开始时间")
        return v


class ConflictDetail(BaseModel):
    participant_type: ParticipantType
    participant_id: int
    participant_name: str
    conflicting_event: str
    conflict_start: datetime
    conflict_end: datetime
    overlap_minutes: int


class ConflictDetectionResult(BaseModel):
    has_conflicts: bool = False
    conflicts: List[ConflictDetail] = Field(default_factory=list)
    conflicting_participants: List[int] = Field(default_factory=list)
    total_overlap_minutes: int = 0


class RecommendedTimeSlot(BaseModel):
    start_time: datetime
    end_time: datetime
    score: float = Field(..., ge=0, le=100, description="推荐分数，越高越好")
    priority_score: float
    complexity_score: float
    courtroom_available: bool
    all_participants_available: bool
    courtroom_id: Optional[int] = None
    courtroom_name: Optional[str] = None
    reason: Optional[str] = None


class HearingScheduleRequest(BaseModel):
    case_id: int
    hearing_type: str
    start_time: datetime
    end_time: datetime
    courtroom_id: Optional[int] = None
    judge_id: Optional[int] = None
    prosecutors: List[ParticipantInfo] = Field(default_factory=list)
    defense_attorneys: List[ParticipantInfo] = Field(default_factory=list)
    parties: List[ParticipantInfo] = Field(default_factory=list)
    witnesses: List[ParticipantInfo] = Field(default_factory=list)
    experts: List[ParticipantInfo] = Field(default_factory=list)
    duration_minutes: Optional[int] = None
    agenda: Optional[List[Dict[str, Any]]] = None
    preparation_notes: Optional[str] = None
    is_public: bool = True
    restriction_reason: Optional[str] = None
    priority: Optional[CasePriority] = None
    complexity: Optional[CaseComplexity] = None
    auto_detect_conflicts: bool = True
    auto_recommend: bool = False
    check_courtroom_availability: bool = True

    @root_validator(pre=True)
    def calculate_duration(cls, values: Dict[str, Any]) -> Dict[str, Any]:
        start = values.get("start_time")
        end = values.get("end_time")
        if start and end and not values.get("duration_minutes"):
            duration = int((end - start).total_seconds() / 60)
            values["duration_minutes"] = duration
        return values


class TimeRecommendationRequest(BaseModel):
    case_id: int
    hearing_type: str
    preferred_date: Optional[date] = None
    date_range_start: Optional[date] = None
    date_range_end: Optional[date] = None
    duration_minutes: int = Field(..., gt=0, lt=480)
    judge_id: Optional[int] = None
    prosecutors: List[ParticipantInfo] = Field(default_factory=list)
    defense_attorneys: List[ParticipantInfo] = Field(default_factory=list)
    parties: List[ParticipantInfo] = Field(default_factory=list)
    priority: CasePriority = CasePriority.NORMAL
    complexity: CaseComplexity = CaseComplexity.STANDARD
    top_n: int = Field(default=5, ge=1, le=20)
    preferred_courtroom_ids: List[int] = Field(default_factory=list)
    work_start_hour: int = Field(default=9, ge=8, le=10)
    work_end_hour: int = Field(default=18, ge=16, le=20)
    lunch_start_hour: int = Field(default=12, ge=11, le=13)
    lunch_end_hour: int = Field(default=14, ge=13, le=15)


class CourtroomBase(BaseModel):
    name: str
    code: str
    building: Optional[str] = None
    floor: Optional[str] = None
    capacity: int = Field(default=20, ge=1)
    has_recording: bool = True
    has_live_broadcast: bool = False
    has_video_conference: bool = False
    equipment: Optional[Dict[str, Any]] = None
    status: CourtroomStatus = CourtroomStatus.AVAILABLE
    description: Optional[str] = None
    is_active: bool = True


class CourtroomCreate(CourtroomBase):
    pass


class CourtroomUpdate(BaseModel):
    name: Optional[str] = None
    code: Optional[str] = None
    building: Optional[str] = None
    floor: Optional[str] = None
    capacity: Optional[int] = None
    has_recording: Optional[bool] = None
    has_live_broadcast: Optional[bool] = None
    has_video_conference: Optional[bool] = None
    equipment: Optional[Dict[str, Any]] = None
    status: Optional[CourtroomStatus] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None


class CourtroomResponse(CourtroomBase):
    id: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CourtroomAvailabilityRequest(BaseModel):
    start_time: datetime
    end_time: datetime
    courtroom_id: Optional[int] = None
    building: Optional[str] = None
    min_capacity: Optional[int] = None
    require_recording: bool = False
    require_live_broadcast: bool = False
    require_video_conference: bool = False


class CourtroomAvailabilityResponse(BaseModel):
    courtroom_id: int
    courtroom_name: str
    is_available: bool
    conflicting_bookings: List[Dict[str, Any]] = Field(default_factory=list)


class CourtroomBookingRequest(BaseModel):
    courtroom_id: int
    title: str
    start_time: datetime
    end_time: datetime
    booking_type: str = "hearing"
    hearing_id: Optional[int] = None
    booked_by: Optional[int] = None
    is_recurring: bool = False


class CourtroomBookingResponse(BaseModel):
    id: int
    courtroom_id: int
    hearing_id: Optional[int] = None
    title: str
    start_time: datetime
    end_time: datetime
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


class CourtroomLockRequest(BaseModel):
    courtroom_id: int
    start_time: datetime
    end_time: datetime
    reason: str
    locked_by: int
    lock_duration_minutes: int = Field(default=30, ge=5, le=120)


class HearingBase(BaseModel):
    case_id: int
    hearing_type: str
    status: HearingStatus = HearingStatus.SCHEDULED
    courtroom_id: Optional[int] = None
    start_time: datetime
    end_time: datetime
    duration_minutes: Optional[int] = None
    judge_id: Optional[int] = None
    prosecutors: Optional[List[Dict[str, Any]]] = None
    defense_attorneys: Optional[List[Dict[str, Any]]] = None
    parties: Optional[List[Dict[str, Any]]] = None
    witnesses: Optional[List[Dict[str, Any]]] = None
    experts: Optional[List[Dict[str, Any]]] = None
    other_attendees: Optional[List[Dict[str, Any]]] = None
    agenda: Optional[List[Dict[str, Any]]] = None
    preparation_notes: Optional[str] = None
    is_public: bool = True
    restriction_reason: Optional[str] = None


class HearingCreate(HearingBase):
    pass


class HearingUpdate(BaseModel):
    status: Optional[HearingStatus] = None
    courtroom_id: Optional[int] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    duration_minutes: Optional[int] = None
    judge_id: Optional[int] = None
    prosecutors: Optional[List[Dict[str, Any]]] = None
    defense_attorneys: Optional[List[Dict[str, Any]]] = None
    parties: Optional[List[Dict[str, Any]]] = None
    witnesses: Optional[List[Dict[str, Any]]] = None
    experts: Optional[List[Dict[str, Any]]] = None
    agenda: Optional[List[Dict[str, Any]]] = None
    preparation_notes: Optional[str] = None
    is_public: Optional[bool] = None
    restriction_reason: Optional[str] = None
    actual_start_time: Optional[datetime] = None
    actual_end_time: Optional[datetime] = None
    presiding_judge: Optional[str] = None
    collegial_panel: Optional[List[Dict[str, Any]]] = None
    clerk: Optional[str] = None
    negotiation_status: Optional[str] = None
    negotiation_notes: Optional[str] = None


class HearingResponse(HearingBase):
    id: int
    hearing_number: Optional[str] = None
    has_conflicts: bool = False
    conflict_details: Optional[List[ConflictDetail]] = None
    negotiation_status: Optional[str] = None
    actual_start_time: Optional[datetime] = None
    actual_end_time: Optional[datetime] = None
    presiding_judge: Optional[str] = None
    recording_url: Optional[str] = None
    live_broadcast_url: Optional[str] = None
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class HearingConfirmRequest(BaseModel):
    hearing_id: int
    confirmed_by: int
    send_notifications: bool = True
    lock_courtroom: bool = True


class HearingNegotiationRequest(BaseModel):
    hearing_id: int
    sender_id: int
    recipient_ids: List[int]
    message: str
    proposed_times: List[TimeSlot] = Field(default_factory=list)
    response_deadline: Optional[datetime] = None


class HearingNegotiationResponseRequest(BaseModel):
    negotiation_id: int
    response: str
    selected_time: Optional[TimeSlot] = None
    responded_by: int
    notes: Optional[str] = None


class HearingNegotiationResponse(BaseModel):
    id: int
    hearing_id: int
    sender_id: int
    recipient_ids: List[int]
    message: str
    proposed_times: List[TimeSlot]
    response_deadline: Optional[datetime] = None
    status: str
    response: Optional[str] = None
    selected_time: Optional[TimeSlot] = None
    responded_by: Optional[int] = None
    responded_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        from_attributes = True


class HearingListResponse(BaseModel):
    total: int
    items: List[HearingResponse]


class CourtroomListResponse(BaseModel):
    total: int
    items: List[CourtroomResponse]
