from datetime import datetime
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict

from app.models.case import CaseType, CaseStatus, CasePriority, CaseComplexity, CaseRiskLevel


class Party(BaseModel):
    name: str = Field(..., description="当事人姓名/名称")
    type: str = Field(..., description="当事人类型：自然人/法人/其他组织")
    id_card: Optional[str] = Field(None, description="身份证号（自然人）")
    credit_code: Optional[str] = Field(None, description="统一社会信用代码（法人）")
    address: Optional[str] = Field(None, description="地址")
    phone: Optional[str] = Field(None, description="联系电话")
    email: Optional[str] = Field(None, description="电子邮箱")
    legal_representative: Optional[str] = Field(None, description="法定代表人")


class Attorney(BaseModel):
    name: str = Field(..., description="律师姓名")
    law_firm: str = Field(..., description="律师事务所")
    license_number: str = Field(..., description="执业证号")
    phone: Optional[str] = Field(None, description="联系电话")


class LegalClaim(BaseModel):
    claim_type: str = Field(..., description="请求类型")
    amount: Optional[float] = Field(None, description="请求金额")
    description: str = Field(..., description="请求描述")


class CaseFilingRequest(BaseModel):
    title: str = Field(..., min_length=5, max_length=255, description="案件标题")
    case_type: Optional[CaseType] = Field(None, description="案件类型（可选，系统自动识别）")
    description: str = Field(..., min_length=10, description="案件描述")
    case_facts: str = Field(..., min_length=20, description="案件事实")
    keywords: Optional[List[str]] = Field(None, description="关键词标签")
    cause_of_action: str = Field(..., description="案由")
    
    plaintiff: List[Party] = Field(..., description="原告列表")
    defendant: List[Party] = Field(..., description="被告列表")
    third_parties: Optional[List[Party]] = Field(None, description="第三人列表")
    
    attorneys: Optional[List[Attorney]] = Field(None, description="代理律师")
    prosecutors: Optional[List[Dict[str, Any]]] = Field(None, description="公诉人")
    
    legal_claims: List[LegalClaim] = Field(..., description="诉讼请求")
    
    evidence_count: int = Field(0, ge=0, description="证据数量")
    has_government_party: bool = Field(False, description="是否涉及政府部门")
    has_state_owned_enterprise: bool = Field(False, description="是否涉及国有企业")
    is_group_litigation: bool = Field(False, description="是否群体性诉讼")
    has_public_opinion_risk: bool = Field(False, description="是否有舆情风险")
    has_preservation_application: bool = Field(False, description="是否有保全申请")
    
    involved_amount: float = Field(0.0, ge=0, description="涉案金额")
    time_sensitive: bool = Field(False, description="是否时间敏感")
    social_impact: Optional[str] = Field(None, description="社会影响说明")
    estimated_days: Optional[int] = Field(None, description="预估审理天数")
    
    case_number: Optional[str] = Field(None, description="案件编号（可选，系统自动生成）")
    filing_date: Optional[datetime] = Field(None, description="立案日期")


class CaseCreate(BaseModel):
    title: str
    case_type: CaseType
    status: CaseStatus = CaseStatus.PENDING_REVIEW
    priority: CasePriority = CasePriority.NORMAL
    complexity: CaseComplexity = CaseComplexity.STANDARD
    risk_level: CaseRiskLevel = CaseRiskLevel.NORMAL
    
    description: Optional[str] = None
    keywords: Optional[List[str]] = None
    case_facts: Optional[str] = None
    legal_claims: Optional[List[Dict[str, Any]]] = None
    
    complexity_score: float = 0.0
    urgency_score: float = 0.0
    risk_score: float = 0.0
    sensitivity_flags: Optional[Dict[str, Any]] = None
    
    plaintiff: Optional[List[Dict[str, Any]]] = None
    defendant: Optional[List[Dict[str, Any]]] = None
    third_parties: Optional[List[Dict[str, Any]]] = None
    attorneys: Optional[List[Dict[str, Any]]] = None
    prosecutors: Optional[List[Dict[str, Any]]] = None
    
    case_number: str
    filing_date: datetime = Field(default_factory=datetime.utcnow)
    estimated_days: Optional[int] = None
    deadline: Optional[datetime] = None
    
    judge_id: Optional[int] = None
    assigned_by: Optional[int] = None
    assigned_at: Optional[datetime] = None
    created_by: int
    
    need_leader_review: bool = False
    extra_data: Optional[Dict[str, Any]] = None


class CaseUpdate(BaseModel):
    title: Optional[str] = None
    case_type: Optional[CaseType] = None
    status: Optional[CaseStatus] = None
    priority: Optional[CasePriority] = None
    complexity: Optional[CaseComplexity] = None
    risk_level: Optional[CaseRiskLevel] = None
    
    description: Optional[str] = None
    keywords: Optional[List[str]] = None
    case_facts: Optional[str] = None
    legal_claims: Optional[List[Dict[str, Any]]] = None
    
    plaintiff: Optional[List[Dict[str, Any]]] = None
    defendant: Optional[List[Dict[str, Any]]] = None
    third_parties: Optional[List[Dict[str, Any]]] = None
    attorneys: Optional[List[Dict[str, Any]]] = None
    prosecutors: Optional[List[Dict[str, Any]]] = None
    
    estimated_days: Optional[int] = None
    judge_id: Optional[int] = None
    
    extra_data: Optional[Dict[str, Any]] = None


class ComplexityAssessmentRequest(BaseModel):
    case_type: CaseType
    involved_amount: float
    party_count: int
    evidence_count: int
    legal_relation_complexity: str = Field(..., description="法律关系复杂度：simple/standard/complex/very_complex")
    has_foreign_element: bool = False
    has_expert_evaluation: bool = False
    has_multiple_claims: bool = False


class ComplexityAssessmentResult(BaseModel):
    complexity_score: float
    complexity_level: CaseComplexity
    factors: Dict[str, float]
    suggestions: List[str]


class AssignmentRequest(BaseModel):
    case_id: Optional[int] = None
    case_type: CaseType
    complexity: CaseComplexity
    priority: CasePriority
    preferred_judge_id: Optional[int] = None
    force_assignment: bool = False


class AssignmentResult(BaseModel):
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
    reason: str


class RiskAssessmentRequest(BaseModel):
    has_government_party: bool
    has_state_owned_enterprise: bool
    is_group_litigation: bool
    group_size: int = 0
    has_public_opinion_risk: bool
    involved_amount: float
    case_type: CaseType
    has_criminal_element: bool = False
    has_foreign_element: bool = False
    involves_national_security: bool = False


class RiskAssessmentResult(BaseModel):
    risk_score: float
    risk_level: CaseRiskLevel
    risk_factors: List[str]
    sensitivity_flags: Dict[str, bool]
    need_leader_review: bool
    suggestions: List[str]


class UrgencyAssessmentRequest(BaseModel):
    time_sensitive: bool
    has_preservation_application: bool
    has_public_opinion_risk: bool
    deadline_within_days: Optional[int] = None
    involves_emergency: bool = False


class UrgencyAssessmentResult(BaseModel):
    urgency_score: float
    priority: CasePriority
    factors: Dict[str, float]
    suggestions: List[str]


class DurationPredictionRequest(BaseModel):
    case_type: CaseType
    complexity: CaseComplexity
    judge_id: Optional[int] = None
    involved_amount: float
    evidence_count: int
    party_count: int


class DurationPredictionResult(BaseModel):
    estimated_days: int
    min_days: int
    max_days: int
    confidence: float
    breakdown: Dict[str, int]
    factors: List[str]


class StatusChangeRequest(BaseModel):
    new_status: CaseStatus
    remarks: Optional[str] = None


class CaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_number: str
    title: str
    case_type: CaseType
    status: CaseStatus
    priority: CasePriority
    complexity: CaseComplexity
    risk_level: CaseRiskLevel
    
    description: Optional[str] = None
    keywords: Optional[List[str]] = None
    case_facts: Optional[str] = None
    legal_claims: Optional[List[Dict[str, Any]]] = None
    
    complexity_score: float
    urgency_score: float
    risk_score: float
    sensitivity_flags: Optional[Dict[str, Any]] = None
    
    plaintiff: Optional[List[Dict[str, Any]]] = None
    defendant: Optional[List[Dict[str, Any]]] = None
    third_parties: Optional[List[Dict[str, Any]]] = None
    attorneys: Optional[List[Dict[str, Any]]] = None
    prosecutors: Optional[List[Dict[str, Any]]] = None
    
    filing_date: datetime
    acceptance_date: Optional[datetime] = None
    estimated_days: Optional[int] = None
    actual_days: Optional[int] = None
    deadline: Optional[datetime] = None
    
    judge_id: Optional[int] = None
    judge_name: Optional[str] = None
    assigned_by: Optional[int] = None
    assigned_at: Optional[datetime] = None
    created_by: int
    creator_name: Optional[str] = None
    
    need_leader_review: bool
    leader_reviewed: bool
    leader_reviewed_by: Optional[int] = None
    leader_reviewed_at: Optional[datetime] = None
    
    created_at: datetime
    updated_at: datetime
    extra_data: Optional[Dict[str, Any]] = None


class CaseListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[CaseResponse]


class CaseStatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    old_status: Optional[CaseStatus] = None
    new_status: CaseStatus
    changed_by: Optional[int] = None
    changed_by_name: Optional[str] = None
    changed_at: datetime
    remarks: Optional[str] = None
