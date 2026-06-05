from datetime import datetime
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict


class AlertType(str, Enum):
    WORKLOAD_OVERLOAD = "workload_overload"
    BACKLOG_EXCEEDED = "backlog_exceeded"
    APPEAL_REVERSAL_RISING = "appeal_reversal_rising"
    PERFORMANCE_DECLINING = "performance_declining"
    CASE_RISK_HIGH = "case_risk_high"
    DEADLINE_APPROACHING = "deadline_approaching"
    WEIGHT_ADJUSTMENT = "weight_adjustment"


class AlertLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class AlertStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class RiskScoreDetail(BaseModel):
    workload_score: float = Field(..., description="工作量评分")
    backlog_score: float = Field(..., description="积压率评分")
    appeal_score: float = Field(..., description="上诉改判率评分")
    performance_score: float = Field(..., description="绩效评分")
    total_score: float = Field(..., description="综合风险评分")
    risk_level: str = Field(..., description="风险等级")
    factors: List[str] = Field(default_factory=list, description="风险因素")


class CaseBacklogInfo(BaseModel):
    judge_id: int
    judge_name: str
    department_id: int
    department_name: str
    pending_cases: int
    closed_cases_month: int
    backlog_ratio: float
    department_avg_backlog: float
    ratio_to_average: float
    is_over_threshold: bool
    threshold: float


class AppealReversalTrend(BaseModel):
    judge_id: int
    judge_name: str
    monthly_data: List[Dict[str, Any]]
    is_rising: bool
    consecutive_months: int
    current_rate: float
    previous_rate: float
    change_percentage: float


class WeightAdjustmentSuggestion(BaseModel):
    judge_id: int
    judge_name: str
    current_weight: float
    suggested_weight: float
    adjustment_reason: str
    adjustment_type: str
    confidence_score: float
    impact_analysis: Dict[str, Any]
    suggested_actions: List[str]


class JudgePerformanceStats(BaseModel):
    judge_id: int
    judge_name: str
    department_id: int
    department_name: str
    period_type: str
    period_start: datetime
    period_end: datetime
    total_cases: int
    closed_cases: int
    closure_rate: float
    within_limit_rate: float
    mediation_rate: float
    average_days: float
    appeal_count: int
    appeal_reversal_count: int
    appeal_reversal_rate: float
    case_backlog: int
    backlog_ratio: float
    department_avg_backlog: float
    performance_score: float
    performance_ranking: Optional[int] = None


class RiskAlertCreate(BaseModel):
    alert_type: AlertType
    alert_level: AlertLevel
    case_id: Optional[int] = None
    judge_id: Optional[int] = None
    department_id: Optional[int] = None
    title: str
    message: str
    data: Optional[Dict[str, Any]] = None
    threshold_value: Optional[float] = None
    actual_value: Optional[float] = None
    suggestions: Optional[List[str]] = None


class RiskAlertUpdate(BaseModel):
    status: Optional[AlertStatus] = None
    resolution_notes: Optional[str] = None
    is_resolved: Optional[bool] = None


class RiskAlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    alert_type: str
    alert_level: str
    case_id: Optional[int] = None
    judge_id: Optional[int] = None
    department_id: Optional[int] = None
    title: str
    message: str
    data: Optional[Dict[str, Any]] = None
    threshold_value: Optional[float] = None
    actual_value: Optional[float] = None
    is_resolved: bool
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[int] = None
    resolved_by_name: Optional[str] = None
    resolution_notes: Optional[str] = None
    suggestions: Optional[List[str]] = None
    created_at: datetime


class RiskAlertListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[RiskAlertResponse]


class RiskScoreRequest(BaseModel):
    judge_id: int
    include_factors: Optional[bool] = True


class BacklogCalculationRequest(BaseModel):
    department_id: Optional[int] = None
    threshold_ratio: float = Field(1.5, description="积压率阈值倍数，默认150%")


class WeightAdjustmentRequest(BaseModel):
    judge_id: int
    auto_apply: bool = Field(False, description="是否自动应用调整")


class PerformanceStatsRequest(BaseModel):
    judge_id: Optional[int] = None
    department_id: Optional[int] = None
    period_type: str = Field("monthly", description="统计周期：weekly/monthly/quarterly/yearly")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None


class AlertProcessRequest(BaseModel):
    status: AlertStatus
    resolution_notes: Optional[str] = None
