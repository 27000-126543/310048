from datetime import datetime, date
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict

from app.models.report import ReportType


class KPICategory(str, Enum):
    EFFICIENCY = "efficiency"
    QUALITY = "quality"
    EFFECTIVENESS = "effectiveness"
    SERVICE = "service"


class KPICreate(BaseModel):
    kpi_code: str = Field(..., max_length=50, description="KPI编码")
    name: str = Field(..., max_length=200, description="KPI名称")
    description: Optional[str] = Field(None, description="KPI描述")
    category: Optional[KPICategory] = Field(None, description="KPI分类")
    subcategory: Optional[str] = Field(None, max_length=50, description="KPI子分类")
    calculation_formula: Optional[str] = Field(None, max_length=500, description="计算公式")
    unit: Optional[str] = Field(None, max_length=20, description="单位")
    target_value: Optional[float] = Field(None, description="目标值")
    warning_threshold: Optional[float] = Field(None, description="预警阈值")
    data_source: Optional[str] = Field(None, max_length=200, description="数据来源")
    is_active: bool = Field(True, description="是否启用")


class KPIUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = None
    category: Optional[KPICategory] = None
    subcategory: Optional[str] = None
    calculation_formula: Optional[str] = None
    unit: Optional[str] = None
    target_value: Optional[float] = None
    warning_threshold: Optional[float] = None
    data_source: Optional[str] = None
    is_active: Optional[bool] = None


class KPIResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kpi_code: str
    name: str
    description: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    calculation_formula: Optional[str] = None
    unit: Optional[str] = None
    target_value: Optional[float] = None
    warning_threshold: Optional[float] = None
    data_source: Optional[str] = None
    is_active: bool
    created_at: datetime


class KPIListResponse(BaseModel):
    total: int
    items: List[KPIResponse]


class KPIDataCreate(BaseModel):
    kpi_id: int
    period_type: str = Field(..., max_length=20, description="周期类型：daily/weekly/monthly/quarterly/yearly")
    period_date: datetime = Field(..., description="周期日期")
    judge_id: Optional[int] = Field(None, description="法官ID")
    department_id: Optional[int] = Field(None, description="庭室ID")
    case_type: Optional[str] = Field(None, max_length=50, description="案由类型")
    actual_value: float = Field(..., description="实际值")
    numerator: Optional[float] = Field(None, description="分子")
    denominator: Optional[float] = Field(None, description="分母")


class KPIDataResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kpi_id: int
    kpi_name: Optional[str] = None
    kpi_code: Optional[str] = None
    period_type: str
    period_date: datetime
    judge_id: Optional[int] = None
    judge_name: Optional[str] = None
    department_id: Optional[int] = None
    department_name: Optional[str] = None
    case_type: Optional[str] = None
    actual_value: float
    target_value: Optional[float] = None
    variance: Optional[float] = None
    variance_percentage: Optional[float] = None
    numerator: Optional[float] = None
    denominator: Optional[float] = None
    data_quality_score: float
    calculated_at: datetime


class KPIDataQuery(BaseModel):
    kpi_id: Optional[int] = None
    kpi_code: Optional[str] = None
    period_type: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    judge_id: Optional[int] = None
    department_id: Optional[int] = None
    case_type: Optional[str] = None


class KPIDataListResponse(BaseModel):
    total: int
    items: List[KPIDataResponse]


class JudgeStatistics(BaseModel):
    judge_id: int
    judge_name: str
    department_id: Optional[int] = None
    department_name: Optional[str] = None
    total_cases: int = 0
    closed_cases: int = 0
    pending_cases: int = 0
    within_limit_closure_rate: float = 0.0
    average_closure_days: float = 0.0
    mediation_rate: float = 0.0
    appeal_rate: float = 0.0
    appeal_reversal_rate: float = 0.0


class CaseTypeStatistics(BaseModel):
    case_type: str
    case_type_name: str
    total_cases: int = 0
    closed_cases: int = 0
    pending_cases: int = 0
    within_limit_closure_rate: float = 0.0
    average_closure_days: float = 0.0
    mediation_rate: float = 0.0


class DepartmentStatistics(BaseModel):
    department_id: int
    department_name: str
    judge_count: int = 0
    total_cases: int = 0
    closed_cases: int = 0
    pending_cases: int = 0
    within_limit_closure_rate: float = 0.0
    average_closure_days: float = 0.0
    mediation_rate: float = 0.0


class ReportSummary(BaseModel):
    total_cases_filed: int = 0
    total_cases_accepted: int = 0
    total_cases_closed: int = 0
    total_cases_pending: int = 0
    within_limit_closure_rate: float = 0.0
    average_closure_days: float = 0.0
    mediation_rate: float = 0.0
    appeal_rate: float = 0.0
    appeal_reversal_rate: float = 0.0
    execution_completion_rate: float = 0.0


class QualityReportCreate(BaseModel):
    report_type: ReportType = Field(..., description="报告类型")
    report_date: Optional[datetime] = Field(None, description="报告日期")
    period_start: Optional[datetime] = Field(None, description="统计开始时间")
    period_end: Optional[datetime] = Field(None, description="统计结束时间")
    generated_by: Optional[int] = Field(None, description="生成人ID")


class QualityReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    report_type: str
    report_date: datetime
    period_start: datetime
    period_end: datetime
    generated_by: Optional[int] = None
    generated_by_name: Optional[str] = None
    generated_at: datetime

    summary: Optional[ReportSummary] = None
    by_judge: Optional[List[JudgeStatistics]] = None
    by_case_type: Optional[List[CaseTypeStatistics]] = None
    by_department: Optional[List[DepartmentStatistics]] = None

    total_cases_filed: int = 0
    total_cases_accepted: int = 0
    total_cases_closed: int = 0
    total_cases_pending: int = 0

    within_limit_closure_rate: float = 0.0
    average_closure_days: float = 0.0
    mediation_rate: float = 0.0
    appeal_rate: float = 0.0
    appeal_reversal_rate: float = 0.0
    execution_completion_rate: float = 0.0

    case_backlog_distribution: Optional[Dict[str, Any]] = None
    quality_issues: Optional[List[Dict[str, Any]]] = None
    risk_alerts: Optional[List[Dict[str, Any]]] = None
    recommendations: Optional[List[str]] = None

    file_path: Optional[str] = None
    is_archived: bool = False


class QualityReportListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[QualityReportResponse]


class ReportExportRequest(BaseModel):
    report_type: Optional[str] = Field(None, description="报告类型")
    export_type: str = Field(..., max_length=50, description="导出类型：multi_dimension/kpi/case_detail")
    export_format: str = Field("excel", max_length=20, description="导出格式：excel/csv")
    year: Optional[int] = Field(None, description="导出年度")
    period_start: Optional[datetime] = Field(None, description="开始日期")
    period_end: Optional[datetime] = Field(None, description="结束日期")
    include_judge: bool = Field(True, description="是否包含法官维度")
    include_case_type: bool = Field(True, description="是否包含案由维度")
    include_department: bool = Field(True, description="是否包含庭室维度")
    dimensions: Optional[List[str]] = Field(None, description="自定义维度列表")
    filters: Optional[Dict[str, Any]] = Field(None, description="过滤条件")
    kpi_codes: Optional[List[str]] = Field(None, description="指定KPI编码")


class ReportExportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    user_name: Optional[str] = None
    report_id: Optional[int] = None
    export_type: str
    export_format: str
    parameters: Optional[Dict[str, Any]] = None
    status: str
    file_path: Optional[str] = None
    file_size: Optional[int] = None
    download_url: Optional[str] = None
    requested_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None


class ReportGenerateResult(BaseModel):
    report_id: int
    report_type: str
    report_date: datetime
    status: str
    message: str


class ReportGenerateRequest(BaseModel):
    report_type: ReportType = Field(..., description="报告类型")
    period_start: Optional[datetime] = Field(None, description="自定义开始时间")
    period_end: Optional[datetime] = Field(None, description="自定义结束时间")


class MultiDimensionSheetConfig(BaseModel):
    sheet_name: str
    dimensions: List[str]
    metrics: List[str]
    filters: Optional[Dict[str, Any]] = None


class MultiDimensionExportRequest(BaseModel):
    year: int = Field(..., description="导出年度")
    sheets: List[MultiDimensionSheetConfig] = Field(..., description="工作表配置")
    include_summary: bool = Field(True, description="是否包含汇总表")
    include_chart: bool = Field(True, description="是否包含图表")


class TrendDataPoint(BaseModel):
    period: str
    value: float
    count: Optional[int] = None


class KPITrendResponse(BaseModel):
    kpi_code: str
    kpi_name: str
    unit: Optional[str] = None
    target_value: Optional[float] = None
    data: List[TrendDataPoint]


class QualityIssue(BaseModel):
    issue_type: str
    description: str
    severity: str
    case_count: int
    affected_judges: List[int]
    suggestions: List[str]


QualityIssueItem = QualityIssue


class RiskAlertItem(BaseModel):
    alert_type: str
    alert_level: str
    title: str
    message: str
    case_id: Optional[int] = None
    judge_id: Optional[int] = None
    department_id: Optional[int] = None
    actual_value: Optional[float] = None
    threshold_value: Optional[float] = None
