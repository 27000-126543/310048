from datetime import datetime, date
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict

from app.models.judgment import JudgmentStatus


class CitedLaw(BaseModel):
    reference_id: Optional[int] = Field(None, description="法律法规ID")
    title: str = Field(..., description="法规名称")
    reference_number: Optional[str] = Field(None, description="法条编号")
    article_number: Optional[str] = Field(None, description="条款号")
    content: Optional[str] = Field(None, description="引用内容")


class CitedCaseReference(BaseModel):
    case_precedent_id: Optional[int] = Field(None, description="类案ID")
    case_number: str = Field(..., description="案件编号")
    title: str = Field(..., description="案件标题")
    citation_reason: Optional[str] = Field(None, description="引用理由")


class Disposition(BaseModel):
    decision_type: str = Field(..., description="判决类型")
    result: str = Field(..., description="判决结果")
    amount: Optional[float] = Field(None, description="金额")
    sentence: Optional[str] = Field(None, description="刑期")
    details: Optional[Dict[str, Any]] = Field(None, description="详细内容")


class LawValidationDetail(BaseModel):
    reference_id: int
    title: str
    reference_number: Optional[str] = None
    is_valid: bool
    status: str
    expiry_date: Optional[date] = None
    has_amendment: bool = False
    latest_version: Optional[str] = None
    issues: List[str] = Field(default_factory=list)


class LawValidationResult(BaseModel):
    total_count: int = 0
    valid_count: int = 0
    invalid_count: int = 0
    expired_count: int = 0
    amended_count: int = 0
    details: List[LawValidationDetail] = Field(default_factory=list)
    expired_laws: List[LawValidationDetail] = Field(default_factory=list)
    amended_laws: List[LawValidationDetail] = Field(default_factory=list)
    overall_pass: bool = True
    suggestions: List[str] = Field(default_factory=list)
    validated_at: datetime = Field(default_factory=datetime.utcnow)


class SimilarCaseComparison(BaseModel):
    case_precedent_id: int
    case_number: str
    title: str
    similarity_score: float
    decision_direction_match: bool
    decision_direction: Optional[str] = None
    direction_deviation: Optional[str] = None
    sentence_deviation_percent: Optional[float] = None
    sentence_comparison: Optional[Dict[str, Any]] = None
    damages_deviation_percent: Optional[float] = None
    damages_comparison: Optional[Dict[str, Any]] = None
    key_facts_match: bool = True
    legal_issues_match: bool = True
    notes: Optional[str] = None


class CaseConsistencyResult(BaseModel):
    similar_cases_count: int = 0
    matched_cases_count: int = 0
    avg_similarity_score: float = 0.0
    decision_direction_consistency: float = 0.0
    sentence_consistency: float = 0.0
    damages_consistency: float = 0.0
    overall_consistency_score: float = 0.0
    comparisons: List[SimilarCaseComparison] = Field(default_factory=list)
    major_deviations: List[str] = Field(default_factory=list)
    suggestions: List[str] = Field(default_factory=list)
    compared_at: datetime = Field(default_factory=datetime.utcnow)


class DeviationDetectionResult(BaseModel):
    deviation_score: float = 0.0
    exceeds_threshold: bool = False
    threshold_percent: float = 30.0
    deviation_areas: List[Dict[str, Any]] = Field(default_factory=list)
    needs_senior_review: bool = False
    senior_review_reason: Optional[str] = None
    detected_at: datetime = Field(default_factory=datetime.utcnow)


class QualityIssue(BaseModel):
    category: str
    severity: str
    description: str
    location: Optional[str] = None
    suggestion: Optional[str] = None


class QualityScoreDetail(BaseModel):
    format_score: float = Field(0.0, ge=0, le=100, description="格式评分")
    law_accuracy_score: float = Field(0.0, ge=0, le=100, description="法律准确性评分")
    logic_score: float = Field(0.0, ge=0, le=100, description="逻辑性评分")
    reasoning_score: float = Field(0.0, ge=0, le=100, description="说理性评分")
    overall_score: float = Field(0.0, ge=0, le=100, description="综合评分")


class QualityCheckResult(BaseModel):
    scores: QualityScoreDetail = Field(default_factory=QualityScoreDetail)
    issues: List[QualityIssue] = Field(default_factory=list)
    format_issues: List[QualityIssue] = Field(default_factory=list)
    law_accuracy_issues: List[QualityIssue] = Field(default_factory=list)
    logic_issues: List[QualityIssue] = Field(default_factory=list)
    reasoning_issues: List[QualityIssue] = Field(default_factory=list)
    suggestions: List[str] = Field(default_factory=list)
    is_approved: bool = False
    checked_at: datetime = Field(default_factory=datetime.utcnow)


class JudgmentDraftCreate(BaseModel):
    case_id: int = Field(..., description="案件ID")
    title: str = Field(..., min_length=5, max_length=255, description="判决书标题")
    judgment_number: Optional[str] = Field(None, description="判决书编号")
    main_text: Optional[str] = Field(None, description="正文")
    case_summary: Optional[str] = Field(None, description="案件概要")
    facts_found: Optional[str] = Field(None, description="查明事实")
    reasons: Optional[str] = Field(None, description="判决理由")
    decision: Optional[str] = Field(None, description="判决主文")
    disposition: Optional[Disposition] = Field(None, description="判决结果")
    cited_laws: Optional[List[CitedLaw]] = Field(None, description="引用法律法规")
    cited_case_references: Optional[List[CitedCaseReference]] = Field(None, description="引用案例")
    is_public: bool = Field(True, description="是否公开")
    redacted_version: Optional[str] = Field(None, description="脱敏版本")


class JudgmentDraftUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=5, max_length=255)
    main_text: Optional[str] = None
    case_summary: Optional[str] = None
    facts_found: Optional[str] = None
    reasons: Optional[str] = None
    decision: Optional[str] = None
    disposition: Optional[Disposition] = None
    cited_laws: Optional[List[CitedLaw]] = None
    cited_case_references: Optional[List[CitedCaseReference]] = None
    is_public: Optional[bool] = None
    redacted_version: Optional[str] = None


class JudgmentQualityCheckRequest(BaseModel):
    judgment_id: Optional[int] = None
    check_format: bool = True
    check_law_accuracy: bool = True
    check_logic: bool = True
    check_reasoning: bool = True


class SeniorReviewRequest(BaseModel):
    judgment_id: int
    review_comments: Optional[str] = Field(None, description="复审意见")
    is_approved: bool = Field(..., description="是否通过复审")


class JudgmentApprovalRequest(BaseModel):
    judgment_id: int
    approval_comments: Optional[str] = Field(None, description="审核意见")
    is_approved: bool = Field(..., description="是否通过审核")


class JudgmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    judgment_number: Optional[str] = None
    title: str
    status: str
    
    main_text: Optional[str] = None
    case_summary: Optional[str] = None
    facts_found: Optional[str] = None
    reasons: Optional[str] = None
    decision: Optional[str] = None
    disposition: Optional[Dict[str, Any]] = None
    
    cited_laws: Optional[List[Dict[str, Any]]] = None
    cited_case_references: Optional[List[Dict[str, Any]]] = None
    similar_cases: Optional[List[Dict[str, Any]]] = None
    
    laws_validation_result: Optional[Dict[str, Any]] = None
    laws_valid_count: int = 0
    laws_invalid_count: int = 0
    laws_expired: Optional[List[Dict[str, Any]]] = None
    
    case_consistency_result: Optional[Dict[str, Any]] = None
    deviation_score: float = 0.0
    needs_senior_review: bool = False
    senior_review_reason: Optional[str] = None
    
    drafted_by: Optional[int] = None
    drafted_by_name: Optional[str] = None
    drafted_at: Optional[datetime] = None
    
    quality_checked_by: Optional[int] = None
    quality_checked_by_name: Optional[str] = None
    quality_checked_at: Optional[datetime] = None
    quality_check_result: Optional[Dict[str, Any]] = None
    quality_issues: Optional[List[Dict[str, Any]]] = None
    
    reviewed_by: Optional[int] = None
    reviewed_by_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_comments: Optional[str] = None
    
    senior_reviewed_by: Optional[int] = None
    senior_reviewed_by_name: Optional[str] = None
    senior_reviewed_at: Optional[datetime] = None
    senior_review_comments: Optional[str] = None
    
    approved_by: Optional[int] = None
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = None
    
    pronounced_date: Optional[datetime] = None
    effective_date: Optional[datetime] = None
    
    version: int = 1
    is_public: bool = True
    
    created_at: datetime
    updated_at: datetime
    extra_data: Optional[Dict[str, Any]] = None


class JudgmentListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[JudgmentResponse]


class JudgmentQualityReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    judgment_id: int
    reviewer_id: int
    reviewer_name: Optional[str] = None
    review_type: str
    reviewed_at: datetime
    
    format_score: float = 0.0
    law_accuracy_score: float = 0.0
    logic_score: float = 0.0
    reasoning_score: float = 0.0
    overall_score: float = 0.0
    
    issues_found: Optional[List[Dict[str, Any]]] = None
    suggestions: Optional[str] = None
    is_approved: bool = False
    
    created_at: datetime


class LegalReferenceCreate(BaseModel):
    reference_type: str = Field(..., description="法规类型：法律/行政法规/司法解释/部门规章等")
    title: str = Field(..., description="法规名称")
    reference_number: Optional[str] = Field(None, description="发文字号")
    issuing_authority: Optional[str] = Field(None, description="发布机关")
    issue_date: Optional[date] = Field(None, description="发布日期")
    effective_date: Optional[date] = Field(None, description="施行日期")
    expiry_date: Optional[date] = Field(None, description="废止日期")
    is_valid: bool = Field(True, description="是否有效")
    status: Optional[str] = Field(None, description="状态：现行有效/已废止/已修订")
    category: Optional[str] = Field(None, description="类别")
    subcategory: Optional[str] = Field(None, description="子类别")
    content: Optional[str] = Field(None, description="内容")
    summary: Optional[str] = Field(None, description="摘要")
    keywords: Optional[List[str]] = Field(None, description="关键词")
    related_references: Optional[List[Dict[str, Any]]] = Field(None, description="相关法规")
    amendments: Optional[List[Dict[str, Any]]] = Field(None, description="修订记录")
    official_url: Optional[str] = Field(None, description="官方链接")


class LegalReferenceUpdate(BaseModel):
    reference_type: Optional[str] = None
    title: Optional[str] = None
    reference_number: Optional[str] = None
    issuing_authority: Optional[str] = None
    issue_date: Optional[date] = None
    effective_date: Optional[date] = None
    expiry_date: Optional[date] = None
    is_valid: Optional[bool] = None
    status: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    content: Optional[str] = None
    summary: Optional[str] = None
    keywords: Optional[List[str]] = None
    related_references: Optional[List[Dict[str, Any]]] = None
    amendments: Optional[List[Dict[str, Any]]] = None
    official_url: Optional[str] = None


class LegalReferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_type: str
    title: str
    reference_number: Optional[str] = None
    issuing_authority: Optional[str] = None
    issue_date: Optional[date] = None
    effective_date: Optional[date] = None
    expiry_date: Optional[date] = None
    is_valid: bool
    status: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    content: Optional[str] = None
    summary: Optional[str] = None
    keywords: Optional[List[str]] = None
    related_references: Optional[List[Dict[str, Any]]] = None
    amendments: Optional[List[Dict[str, Any]]] = None
    official_url: Optional[str] = None
    version: int = 1
    created_at: datetime
    updated_at: datetime


class LegalReferenceListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[LegalReferenceResponse]


class LegalValidityCheckRequest(BaseModel):
    reference_ids: Optional[List[int]] = Field(None, description="法规ID列表")
    reference_numbers: Optional[List[str]] = Field(None, description="发文字号列表")
    titles: Optional[List[str]] = Field(None, description="法规名称列表")


class LegalValidityCheckResponse(BaseModel):
    checked_count: int
    valid_count: int
    invalid_count: int
    expired_count: int
    amended_count: int
    details: List[LawValidationDetail]
    suggestions: List[str] = Field(default_factory=list)


class CasePrecedentCreate(BaseModel):
    case_number: str = Field(..., description="案件编号")
    title: str = Field(..., description="案件标题")
    case_type: Optional[str] = Field(None, description="案件类型")
    court_level: Optional[str] = Field(None, description="法院层级")
    court_name: Optional[str] = Field(None, description="法院名称")
    judgment_date: Optional[date] = Field(None, description="判决日期")
    is_guidance_case: bool = Field(False, description="是否指导性案例")
    is_typical_case: bool = Field(False, description="是否典型案例")
    keywords: Optional[List[str]] = Field(None, description="关键词")
    legal_issues: Optional[List[str]] = Field(None, description="法律争议点")
    facts: Optional[str] = Field(None, description="案件事实")
    judgment_summary: Optional[str] = Field(None, description="裁判摘要")
    decision_direction: Optional[str] = Field(None, description="裁判方向：支持/部分支持/驳回")
    damages_amount: Optional[float] = Field(None, description="赔偿金额")
    sentence: Optional[str] = Field(None, description="刑期")
    cited_laws: Optional[List[Dict[str, Any]]] = Field(None, description="引用法规")
    analysis: Optional[str] = Field(None, description="案例评析")
    full_text_url: Optional[str] = Field(None, description="全文链接")


class CasePrecedentUpdate(BaseModel):
    case_number: Optional[str] = None
    title: Optional[str] = None
    case_type: Optional[str] = None
    court_level: Optional[str] = None
    court_name: Optional[str] = None
    judgment_date: Optional[date] = None
    is_guidance_case: Optional[bool] = None
    is_typical_case: Optional[bool] = None
    keywords: Optional[List[str]] = None
    legal_issues: Optional[List[str]] = None
    facts: Optional[str] = None
    judgment_summary: Optional[str] = None
    decision_direction: Optional[str] = None
    damages_amount: Optional[float] = None
    sentence: Optional[str] = None
    cited_laws: Optional[List[Dict[str, Any]]] = None
    analysis: Optional[str] = None
    full_text_url: Optional[str] = None


class CasePrecedentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_number: str
    title: str
    case_type: Optional[str] = None
    court_level: Optional[str] = None
    court_name: Optional[str] = None
    judgment_date: Optional[date] = None
    is_guidance_case: bool = False
    is_typical_case: bool = False
    keywords: Optional[List[str]] = None
    legal_issues: Optional[List[str]] = None
    facts: Optional[str] = None
    judgment_summary: Optional[str] = None
    decision_direction: Optional[str] = None
    damages_amount: Optional[float] = None
    sentence: Optional[str] = None
    cited_laws: Optional[List[Dict[str, Any]]] = None
    analysis: Optional[str] = None
    full_text_url: Optional[str] = None
    created_at: datetime


class CasePrecedentListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[CasePrecedentResponse]


class CaseSimilarityQuery(BaseModel):
    case_type: Optional[str] = Field(None, description="案件类型")
    keywords: Optional[List[str]] = Field(None, description="关键词")
    legal_issues: Optional[List[str]] = Field(None, description="法律争议点")
    facts: Optional[str] = Field(None, description="案件事实")
    min_similarity: float = Field(0.6, ge=0, le=1, description="最小相似度")
    max_results: int = Field(10, ge=1, le=100, description="最大返回数量")
    only_guidance_cases: bool = Field(False, description="仅查询指导性案例")


class CaseSimilarityResult(BaseModel):
    case_precedent_id: int
    case_number: str
    title: str
    similarity_score: float
    match_details: Dict[str, Any]
    case_precedent: Optional[CasePrecedentResponse] = None


class CaseSimilarityResponse(BaseModel):
    query: CaseSimilarityQuery
    total_matches: int
    results: List[CaseSimilarityResult]


class AsyncTaskResponse(BaseModel):
    task_id: str
    task_type: str
    status: str
    judgment_id: int
    created_at: datetime
