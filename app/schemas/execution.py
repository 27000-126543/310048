from datetime import datetime
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict

from app.models.execution import ExecutionStatus, PropertyType


class PartyInfo(BaseModel):
    name: str
    type: Optional[str] = None
    id_card: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None


class ExecutionTaskCreate(BaseModel):
    case_id: int
    execution_number: Optional[str] = None
    judgment_amount: float
    applicant: List[Dict[str, Any]]
    respondent: List[Dict[str, Any]]
    region: Optional[str] = None
    priority: str = "normal"
    difficulty_score: float = 0.0
    metadata: Optional[Dict[str, Any]] = None


class ExecutionTaskUpdate(BaseModel):
    status: Optional[ExecutionStatus] = None
    executed_amount: Optional[float] = None
    interest_amount: Optional[float] = None
    court_fees: Optional[float] = None
    execution_fees: Optional[float] = None
    priority: Optional[str] = None
    notes: Optional[str] = None
    execution_measures: Optional[List[Dict[str, Any]]] = None
    obstacles: Optional[List[Dict[str, Any]]] = None
    metadata: Optional[Dict[str, Any]] = None


class ExecutionTaskAssignRequest(BaseModel):
    execution_task_id: int
    region: str
    property_types: List[PropertyType]
    priority: str = "normal"
    difficulty_score: float = 0.0
    preferred_judge_id: Optional[int] = None
    force_assignment: bool = False


class ExecutionJudgeMatchResult(BaseModel):
    judge_id: int
    judge_name: str
    department: str
    position: str
    match_score: float
    current_load: int
    max_load: int
    allocation_weight: float
    historical_case_count: int
    average_closure_days: float
    region_match: bool
    property_type_match: List[str]
    reason: str


class ExecutionTaskAssignResult(BaseModel):
    judge_id: int
    judge_name: str
    match_score: float
    assigned_by: Optional[int] = None
    assigned_at: Optional[datetime] = None
    assignment_reason: str


class PropertyClueCreate(BaseModel):
    execution_task_id: int
    property_type: PropertyType
    title: str
    description: Optional[str] = None
    owner_name: Optional[str] = None
    owner_id_card: Optional[str] = None
    bank_name: Optional[str] = None
    bank_account: Optional[str] = None
    branch: Optional[str] = None
    estimated_balance: Optional[float] = None
    property_address: Optional[str] = None
    property_certificate: Optional[str] = None
    property_area: Optional[float] = None
    property_value: Optional[float] = None
    is_mortgaged: bool = False
    mortgagee: Optional[str] = None
    vehicle_plate: Optional[str] = None
    vehicle_type: Optional[str] = None
    vehicle_value: Optional[float] = None
    securities_account: Optional[str] = None
    securities_type: Optional[str] = None
    estimated_value: Optional[float] = None
    region: Optional[str] = None
    priority: int = 1
    metadata: Optional[Dict[str, Any]] = None


class PropertyClueUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    verification_status: Optional[str] = None
    verification_notes: Optional[str] = None
    is_valid: Optional[bool] = None
    priority: Optional[int] = None
    estimated_value: Optional[float] = None
    metadata: Optional[Dict[str, Any]] = None


class PropertyClueVerifyRequest(BaseModel):
    verification_status: str
    verification_notes: Optional[str] = None


class ExecutionActionCreate(BaseModel):
    execution_task_id: int
    property_clue_id: Optional[int] = None
    action_type: str
    title: str
    description: Optional[str] = None
    amount_involved: Optional[float] = None
    documents: Optional[List[Dict[str, Any]]] = None


class ExecutionActionUpdate(BaseModel):
    status: Optional[str] = None
    completed_date: Optional[datetime] = None
    result: Optional[str] = None
    recovered_amount: Optional[float] = None


class ExecutionActionType(str, Enum):
    FREEZE = "freeze"
    SEIZE = "seize"
    AUCTION = "auction"
    DISTRIBUTION = "distribution"
    INQUIRY = "inquiry"
    DETENTION = "detention"
    RESTRICT_CONSUMPTION = "restrict_consumption"
    INCLUDE_DISHONEST = "include_dishonest"
    OTHER = "other"


class PropertyDisposalRequest(BaseModel):
    property_clue_id: int
    action_type: ExecutionActionType
    title: str
    description: Optional[str] = None
    amount_involved: Optional[float] = None
    freeze_period_months: Optional[int] = None
    documents: Optional[List[Dict[str, Any]]] = None


class ExecutionProgressUpdate(BaseModel):
    status: ExecutionStatus
    progress_description: str
    remarks: Optional[str] = None


class SuperviseRequest(BaseModel):
    execution_task_id: int
    reason: str
    supervise_level: str = "director"
    deadline: Optional[datetime] = None


class SuperviseResponse(BaseModel):
    execution_task_id: int
    is_escalated: bool
    escalated_at: Optional[datetime] = None
    escalated_to: Optional[int] = None
    escalated_to_name: Optional[str] = None
    escalation_reason: Optional[str] = None
    deadline: Optional[datetime] = None


class ExecutionStatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    execution_task_id: int
    old_status: Optional[ExecutionStatus] = None
    new_status: ExecutionStatus
    changed_by: Optional[int] = None
    changed_by_name: Optional[str] = None
    changed_at: datetime
    remarks: Optional[str] = None


class PropertyClueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    execution_task_id: int
    property_type: PropertyType
    title: str
    description: Optional[str] = None
    owner_name: Optional[str] = None
    owner_id_card: Optional[str] = None
    bank_name: Optional[str] = None
    bank_account: Optional[str] = None
    branch: Optional[str] = None
    estimated_balance: Optional[float] = None
    property_address: Optional[str] = None
    property_certificate: Optional[str] = None
    property_area: Optional[float] = None
    property_value: Optional[float] = None
    is_mortgaged: bool = False
    mortgagee: Optional[str] = None
    vehicle_plate: Optional[str] = None
    vehicle_type: Optional[str] = None
    vehicle_value: Optional[float] = None
    securities_account: Optional[str] = None
    securities_type: Optional[str] = None
    estimated_value: Optional[float] = None
    region: Optional[str] = None
    verification_status: str
    verified_by: Optional[int] = None
    verified_at: Optional[datetime] = None
    verification_notes: Optional[str] = None
    is_valid: bool
    priority: int
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    extra_data: Optional[Dict[str, Any]] = None


class ExecutionActionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    execution_task_id: int
    property_clue_id: Optional[int] = None
    action_type: str
    title: str
    description: Optional[str] = None
    action_date: datetime
    completed_date: Optional[datetime] = None
    status: str
    amount_involved: Optional[float] = None
    recovered_amount: float = 0.0
    executed_by: Optional[int] = None
    executed_by_name: Optional[str] = None
    result: Optional[str] = None
    documents: Optional[List[Dict[str, Any]]] = None
    created_at: datetime
    updated_at: datetime


class ExecutionTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    case_number: Optional[str] = None
    case_title: Optional[str] = None
    execution_number: str
    status: ExecutionStatus
    application_date: datetime
    applicant: Optional[List[Dict[str, Any]]] = None
    respondent: Optional[List[Dict[str, Any]]] = None
    judgment_amount: float
    executed_amount: float = 0.0
    remaining_amount: float
    interest_amount: float = 0.0
    court_fees: float = 0.0
    execution_fees: float = 0.0
    judge_id: Optional[int] = None
    judge_name: Optional[str] = None
    assigned_by: Optional[int] = None
    assigned_at: Optional[datetime] = None
    assignment_reason: Optional[str] = None
    priority: str
    region: Optional[str] = None
    difficulty_score: float = 0.0
    deadline: Optional[datetime] = None
    start_date: Optional[datetime] = None
    completed_date: Optional[datetime] = None
    actual_days: Optional[int] = None
    is_overdue: bool = False
    overdue_days: int = 0
    is_escalated: bool = False
    escalated_at: Optional[datetime] = None
    escalated_to: Optional[int] = None
    escalated_to_name: Optional[str] = None
    escalation_reason: Optional[str] = None
    execution_measures: Optional[List[Dict[str, Any]]] = None
    obstacles: Optional[List[Dict[str, Any]]] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    extra_data: Optional[Dict[str, Any]] = None


class ExecutionTaskListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[ExecutionTaskResponse]


class ExecutionStatisticsResponse(BaseModel):
    total_tasks: int
    pending_tasks: int
    in_progress_tasks: int
    completed_tasks: int
    overdue_tasks: int
    escalated_tasks: int
    total_judgment_amount: float
    total_executed_amount: float
    execution_rate: float
    average_execution_days: float


class ExecutionReminderRequest(BaseModel):
    execution_task_id: int
    reminder_type: str = "progress"
    message: Optional[str] = None
    recipient_ids: Optional[List[int]] = None
