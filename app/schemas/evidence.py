from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, field_validator

from app.models.evidence import EvidenceStatus, EvidenceType


class EvidenceSubmit(BaseModel):
    case_id: int = Field(..., description="案件ID")
    evidence_type: EvidenceType = Field(..., description="证据类型")
    title: str = Field(..., max_length=255, description="证据标题")
    description: Optional[str] = Field(None, description="证据描述")
    file_name: Optional[str] = Field(None, max_length=255, description="文件名")
    file_path: Optional[str] = Field(None, max_length=500, description="文件存储路径")
    file_size: Optional[int] = Field(None, description="文件大小（字节）")
    file_hash: Optional[str] = Field(None, max_length=64, description="文件哈希值")
    file_format: Optional[str] = Field(None, max_length=50, description="文件格式")
    mime_type: Optional[str] = Field(None, max_length=100, description="MIME类型")
    submitter_id: Optional[int] = Field(None, description="提交人ID")
    submitter_name: Optional[str] = Field(None, max_length=100, description="提交人姓名")
    submitter_role: Optional[str] = Field(None, max_length=50, description="提交人角色")
    parent_evidence_id: Optional[int] = Field(None, description="关联父证据ID")
    related_evidence_ids: Optional[List[int]] = Field(None, description="关联证据ID列表")
    metadata: Optional[Dict[str, Any]] = Field(default_factory=dict, description="元数据")
    signature: Optional[str] = Field(None, description="数字签名")

    @field_validator('title')
    def title_not_empty(cls, v):
        if not v or not v.strip():
            raise ValueError('证据标题不能为空')
        return v.strip()


class EvidenceCorrectionSubmit(BaseModel):
    evidence_id: int = Field(..., description="证据ID")
    title: Optional[str] = Field(None, max_length=255, description="证据标题")
    description: Optional[str] = Field(None, description="证据描述")
    file_name: Optional[str] = Field(None, max_length=255, description="文件名")
    file_path: Optional[str] = Field(None, max_length=500, description="文件存储路径")
    file_size: Optional[int] = Field(None, description="文件大小（字节）")
    file_hash: Optional[str] = Field(None, max_length=64, description="文件哈希值")
    file_format: Optional[str] = Field(None, max_length=50, description="文件格式")
    mime_type: Optional[str] = Field(None, max_length=100, description="MIME类型")
    metadata: Optional[Dict[str, Any]] = Field(None, description="元数据")
    signature: Optional[str] = Field(None, description="数字签名")
    correction_remarks: Optional[str] = Field(None, description="补正说明")


class ValidationErrorDetail(BaseModel):
    field: str = Field(..., description="错误字段")
    error_code: str = Field(..., description="错误代码")
    error_message: str = Field(..., description="错误信息")
    suggestion: Optional[str] = Field(None, description="修改建议")


class FormatValidationResult(BaseModel):
    valid: bool = Field(..., description="是否通过")
    extension_valid: bool = Field(..., description="扩展名是否有效")
    mime_valid: bool = Field(..., description="MIME类型是否有效")
    size_valid: bool = Field(..., description="大小是否符合限制")
    file_header_valid: bool = Field(..., description="文件头检测是否通过")
    actual_extension: Optional[str] = Field(None, description="检测到的实际扩展名")
    actual_mime: Optional[str] = Field(None, description="检测到的实际MIME类型")
    errors: List[ValidationErrorDetail] = Field(default_factory=list, description="错误详情")


class CompletenessCheckResult(BaseModel):
    valid: bool = Field(..., description="是否通过")
    required_fields_present: bool = Field(..., description="必填字段是否齐全")
    signature_valid: bool = Field(..., description="签名是否有效")
    hash_valid: bool = Field(..., description="哈希校验是否通过")
    related_evidences_complete: bool = Field(..., description="关联证据是否齐全")
    missing_fields: List[str] = Field(default_factory=list, description="缺失的必填字段")
    missing_related_evidences: List[int] = Field(default_factory=list, description="缺失的关联证据ID")
    errors: List[ValidationErrorDetail] = Field(default_factory=list, description="错误详情")


class ComplianceCheckResult(BaseModel):
    valid: bool = Field(..., description="是否通过")
    sensitive_words_found: bool = Field(..., description="是否发现敏感词")
    rule_matched: bool = Field(..., description="是否符合证据规则")
    classified_content_found: bool = Field(..., description="是否发现涉密内容")
    sensitive_words: List[str] = Field(default_factory=list, description="检测到的敏感词列表")
    matched_rules: List[str] = Field(default_factory=list, description="匹配的证据规则")
    classified_flags: List[str] = Field(default_factory=list, description="涉密标识")
    errors: List[ValidationErrorDetail] = Field(default_factory=list, description="错误详情")


class EvidenceValidationResult(BaseModel):
    format_valid: bool = Field(..., description="格式校验结果")
    completeness_valid: bool = Field(..., description="完整性检查结果")
    compliance_valid: bool = Field(..., description="合规性审核结果")
    overall_valid: bool = Field(..., description="综合校验结果")
    overall_score: float = Field(..., description="综合评分")
    format_result: FormatValidationResult = Field(..., description="格式校验详情")
    completeness_result: CompletenessCheckResult = Field(..., description="完整性检查详情")
    compliance_result: ComplianceCheckResult = Field(..., description="合规性审核详情")
    all_errors: List[ValidationErrorDetail] = Field(default_factory=list, description="所有错误")


class EvidenceReview(BaseModel):
    evidence_id: int = Field(..., description="证据ID")
    reviewer_id: int = Field(..., description="审核人ID")
    review_result: EvidenceStatus = Field(..., description="审核结果")
    review_comments: Optional[str] = Field(None, description="审核意见")
    correction_requirements: Optional[str] = Field(None, description="补正要求")
    correction_deadline: Optional[datetime] = Field(None, description="补正期限")
    admissibility: Optional[str] = Field(None, description="可采性判定")
    admissibility_reason: Optional[str] = Field(None, description="可采性理由")
    auto_reject: bool = Field(False, description="是否自动退回")


class CorrectionRequirement(BaseModel):
    field: str = Field(..., description="需要补正的字段")
    requirement: str = Field(..., description="补正要求")
    reason: str = Field(..., description="补正原因")
    examples: Optional[List[str]] = Field(None, description="示例")


class EvidenceAutoRejectResult(BaseModel):
    rejected: bool = Field(..., description="是否自动退回")
    reason: str = Field(..., description="退回原因")
    correction_requirements: List[CorrectionRequirement] = Field(default_factory=list, description="具体补正要求")
    correction_deadline: datetime = Field(..., description="补正期限")


class EvidenceResponse(BaseModel):
    id: int
    case_id: int
    submission_number: Optional[str]
    evidence_type: EvidenceType
    title: str
    description: Optional[str]
    file_name: Optional[str]
    file_size: Optional[int]
    file_format: Optional[str]
    mime_type: Optional[str]
    submitter_id: Optional[int]
    submitter_name: Optional[str]
    submitter_role: Optional[str]
    submitted_at: datetime
    status: EvidenceStatus
    reviewed_by: Optional[int]
    reviewed_at: Optional[datetime]
    format_valid: Optional[bool]
    completeness_valid: Optional[bool]
    compliance_valid: Optional[bool]
    overall_score: float
    validation_errors: Optional[Any]
    correction_requirements: Optional[str]
    correction_deadline: Optional[datetime]
    corrected_at: Optional[datetime]
    correction_count: int
    admissibility: Optional[str]
    admissibility_reason: Optional[str]
    admitted_at: Optional[datetime]
    parent_evidence_id: Optional[int]
    created_at: datetime
    updated_at: datetime
    extra_data: Optional[Dict[str, Any]]

    class Config:
        from_attributes = True


class EvidenceListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[EvidenceResponse]


class EvidenceDeadlineReminder(BaseModel):
    evidence_id: int
    title: str
    case_id: int
    deadline: datetime
    remaining_hours: float
    correction_count: int


class EvidenceWithdrawnResult(BaseModel):
    evidence_id: int
    title: str
    case_id: int
    reason: str
    withdrawn_at: datetime
