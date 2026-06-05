from datetime import datetime
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field


class CourtRecordStatus(str, Enum):
    DRAFT = "draft"
    ASR_PROCESSING = "asr_processing"
    ASR_COMPLETED = "asr_completed"
    TRANSCRIBED = "transcribed"
    COMPARING = "comparing"
    COMPARISON_COMPLETED = "comparison_completed"
    NEEDS_REVIEW = "needs_review"
    REVIEWING = "reviewing"
    REVIEWED = "reviewed"
    FINALIZING = "finalizing"
    FINALIZED = "finalized"


class DifferenceCategory(str, Enum):
    CLAIM = "claim"
    FACT_FINDING = "fact_finding"
    EVIDENCE_ADMISSION = "evidence_admission"
    LAW_APPLICATION = "law_application"
    JUDGMENT_MAIN = "judgment_main"
    OTHER = "other"


class DifferenceSeverity(str, Enum):
    MINOR = "minor"
    MODERATE = "moderate"
    MAJOR = "major"
    CRITICAL = "critical"


class ASRSegment(BaseModel):
    segment_id: int
    start_time: float
    end_time: float
    text: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    speaker: Optional[str] = None


class ASRUploadRequest(BaseModel):
    hearing_id: int
    audio_file_path: Optional[str] = None
    audio_duration_seconds: Optional[int] = None
    asr_text: Optional[str] = None
    asr_segments: Optional[List[ASRSegment]] = None
    asr_confidence: Optional[float] = None


class ASRProcessingResponse(BaseModel):
    record_id: int
    status: str
    asr_text: str
    asr_confidence: float
    segment_count: int
    processing_time: float


class DifferenceHighlight(BaseModel):
    asr_start: int
    asr_end: int
    transcript_start: int
    transcript_end: int
    asr_text: str
    transcript_text: str


class DifferenceItem(BaseModel):
    id: str
    category: DifferenceCategory
    severity: DifferenceSeverity
    description: str
    asr_text: str
    transcript_text: str
    highlight: DifferenceHighlight
    context_before: Optional[str] = None
    context_after: Optional[str] = None
    is_key_difference: bool = False


class ComparisonResult(BaseModel):
    total_differences: int
    key_difference_count: int
    category_breakdown: Dict[DifferenceCategory, int] = Field(default_factory=dict)
    severity_breakdown: Dict[DifferenceSeverity, int] = Field(default_factory=dict)
    similarities: List[Dict[str, Any]] = Field(default_factory=list)
    differences: List[DifferenceItem] = Field(default_factory=list)
    overall_similarity: float = Field(..., ge=0.0, le=1.0)
    needs_manual_review: bool = False
    review_reason: Optional[str] = None


class TranscriptUpdateRequest(BaseModel):
    transcript_text: str
    edited_by: Optional[int] = None


class ComparisonRequest(BaseModel):
    record_id: int
    auto_mark_key_differences: bool = True
    threshold: float = Field(default=0.8, ge=0.0, le=1.0)


class ReviewRequest(BaseModel):
    record_id: int
    reviewer_id: int
    review_notes: Optional[str] = None
    accepted_changes: Optional[List[str]] = None
    rejected_changes: Optional[List[str]] = None
    manual_corrections: Optional[Dict[str, str]] = None


class ReviewLogItem(BaseModel):
    id: Optional[int] = None
    reviewer_id: int
    reviewed_at: datetime
    review_action: str
    review_notes: Optional[str] = None
    changes_made: Optional[Dict[str, Any]] = None


class FinalizeRequest(BaseModel):
    record_id: int
    finalized_by: int
    final_notes: Optional[str] = None


class CourtRecordBase(BaseModel):
    case_id: int
    hearing_id: int
    record_type: str = "hearing_transcript"
    status: CourtRecordStatus = CourtRecordStatus.DRAFT
    participants: Optional[List[Dict[str, Any]]] = None


class CourtRecordCreate(CourtRecordBase):
    pass


class CourtRecordUpdate(BaseModel):
    status: Optional[CourtRecordStatus] = None
    manual_transcript: Optional[str] = None
    transcript_edited_by: Optional[int] = None
    transcript_edited_at: Optional[datetime] = None
    review_notes: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class CourtRecordListItem(BaseModel):
    id: int
    case_id: int
    hearing_id: int
    record_type: str
    status: CourtRecordStatus
    difference_count: int
    needs_review: bool
    created_at: datetime
    updated_at: datetime
    case_number: Optional[str] = None
    hearing_type: Optional[str] = None
    hearing_date: Optional[datetime] = None

    class Config:
        from_attributes = True


class CourtRecordDetail(BaseModel):
    id: int
    case_id: int
    hearing_id: int
    record_type: str
    status: CourtRecordStatus

    asr_text: Optional[str] = None
    asr_confidence: Optional[float] = None
    asr_segments: Optional[List[ASRSegment]] = None

    manual_transcript: Optional[str] = None
    transcript_edited_by: Optional[int] = None
    transcript_edited_at: Optional[datetime] = None

    comparison_result: Optional[ComparisonResult] = None
    difference_count: int = 0
    differences: Optional[List[DifferenceItem]] = None
    needs_review: bool = False
    reviewed_by: Optional[int] = None
    reviewed_at: Optional[datetime] = None
    review_notes: Optional[str] = None

    final_transcript: Optional[str] = None
    finalized_by: Optional[int] = None
    finalized_at: Optional[datetime] = None

    audio_file_path: Optional[str] = None
    audio_duration_seconds: Optional[int] = None
    recording_start_time: Optional[datetime] = None
    recording_end_time: Optional[datetime] = None

    participants: Optional[List[Dict[str, Any]]] = None
    speaker_segments: Optional[List[Dict[str, Any]]] = None

    review_logs: Optional[List[ReviewLogItem]] = None

    created_at: datetime
    updated_at: datetime
    extra_data: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


class CourtRecordListResponse(BaseModel):
    total: int
    items: List[CourtRecordListItem]


class KeyDifferenceStats(BaseModel):
    category: DifferenceCategory
    count: int
    severity_levels: Dict[DifferenceSeverity, int]
