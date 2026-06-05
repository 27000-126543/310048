import os
import re
import hashlib
import mimetypes
from datetime import datetime, timedelta
from typing import Optional, List, Tuple, Dict, Any
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.evidence import Evidence, EvidenceAuditLog, EvidenceStatus, EvidenceType, EvidenceTemplate
from app.schemas.evidence import (
    EvidenceSubmit,
    EvidenceCorrectionSubmit,
    EvidenceReview,
    EvidenceValidationResult,
    FormatValidationResult,
    CompletenessCheckResult,
    ComplianceCheckResult,
    ValidationErrorDetail,
    EvidenceAutoRejectResult,
    CorrectionRequirement,
)

FILE_HEADER_SIGNATURES = {
    b'%PDF': '.pdf',
    b'PK\x03\x04': ['.docx', '.xlsx', '.pptx', '.zip'],
    b'\xd0\xcf\x11\xe0': ['.doc', '.xls', '.ppt'],
    b'\xff\xd8\xff': ['.jpg', '.jpeg'],
    b'\x89PNG\r\n\x1a\n': '.png',
    b'GIF87a': '.gif',
    b'GIF89a': '.gif',
    b'RIFF': ['.wav', '.avi'],
    b'ID3': '.mp3',
    b'\x00\x00\x00\x18ftypmp42': '.mp4',
    b'\x00\x00\x00\x1cftypisom': '.mp4',
    b'\x00\x00\x00\x20ftyp3gp5': '.mp4',
    b'BM': '.bmp',
}

SENSITIVE_WORDS = [
    '机密', '绝密', '秘密', '内部文件', '不得外传',
    '国家秘密', '工作秘密', '敏感信息', '个人隐私',
    '银行卡号', '身份证号', '密码', '密钥',
]

EVIDENCE_RULES = {
    EvidenceType.DOCUMENT: {
        'required_fields': ['title', 'description', 'file_name', 'file_path'],
        'allowed_formats': ['.pdf', '.doc', '.docx', '.txt'],
        'max_size_mb': 50,
    },
    EvidenceType.IMAGE: {
        'required_fields': ['title', 'file_name', 'file_path'],
        'allowed_formats': ['.jpg', '.jpeg', '.png', '.gif', '.bmp'],
        'max_size_mb': 20,
    },
    EvidenceType.AUDIO: {
        'required_fields': ['title', 'file_name', 'file_path'],
        'allowed_formats': ['.mp3', '.wav'],
        'max_size_mb': 200,
    },
    EvidenceType.VIDEO: {
        'required_fields': ['title', 'file_name', 'file_path'],
        'allowed_formats': ['.mp4', '.avi'],
        'max_size_mb': 1024,
    },
    EvidenceType.TESTIMONY: {
        'required_fields': ['title', 'description', 'submitter_name'],
        'allowed_formats': ['.pdf', '.doc', '.docx'],
        'max_size_mb': 20,
    },
    EvidenceType.EXPERT_REPORT: {
        'required_fields': ['title', 'description', 'file_name', 'file_path'],
        'allowed_formats': ['.pdf', '.doc', '.docx'],
        'max_size_mb': 100,
    },
    EvidenceType.RECORD: {
        'required_fields': ['title', 'description', 'file_name', 'file_path'],
        'allowed_formats': ['.pdf', '.doc', '.docx'],
        'max_size_mb': 50,
    },
    EvidenceType.PHYSICAL: {
        'required_fields': ['title', 'description', 'submitter_name'],
        'allowed_formats': ['.jpg', '.jpeg', '.png'],
        'max_size_mb': 20,
    },
    EvidenceType.OTHER: {
        'required_fields': ['title', 'description'],
        'allowed_formats': ['.pdf', '.doc', '.docx', '.jpg', '.jpeg', '.png'],
        'max_size_mb': 50,
    },
}


class EvidenceService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def submit_evidence(self, submit_data: EvidenceSubmit) -> Evidence:
        submission_number = await self._generate_submission_number()
        evidence = Evidence(
            case_id=submit_data.case_id,
            submission_number=submission_number,
            evidence_type=submit_data.evidence_type,
            title=submit_data.title,
            description=submit_data.description,
            file_name=submit_data.file_name,
            file_path=submit_data.file_path,
            file_size=submit_data.file_size,
            file_hash=submit_data.file_hash,
            file_format=submit_data.file_format,
            mime_type=submit_data.mime_type,
            submitter_id=submit_data.submitter_id,
            submitter_name=submit_data.submitter_name,
            submitter_role=submit_data.submitter_role,
            parent_evidence_id=submit_data.parent_evidence_id,
            extra_data=submit_data.metadata or {},
            status=EvidenceStatus.SUBMITTED,
        )
        self.db.add(evidence)
        await self.db.flush()

        validation_result = await self.validate_evidence(evidence, submit_data.related_evidence_ids, submit_data.signature)
        evidence.format_valid = validation_result.format_valid
        evidence.completeness_valid = validation_result.completeness_valid
        evidence.compliance_valid = validation_result.compliance_valid
        evidence.overall_score = validation_result.overall_score
        evidence.validation_errors = [e.model_dump(mode='json') for e in validation_result.all_errors]

        auto_reject_result = await self.check_auto_reject(evidence, validation_result)
        if auto_reject_result.rejected:
            evidence.status = EvidenceStatus.NEEDS_CORRECTION
            evidence.correction_requirements = self._format_correction_requirements(auto_reject_result)
            evidence.correction_deadline = auto_reject_result.correction_deadline
            evidence.correction_count = 0

        await self._create_audit_log(evidence.id, "submit", submit_data.submitter_id, {
            "validation_result": validation_result.model_dump(),
            "auto_reject_result": auto_reject_result.model_dump() if auto_reject_result.rejected else None,
        })

        await self.db.commit()
        await self.db.refresh(evidence)
        return evidence

    async def validate_evidence(
        self,
        evidence: Evidence,
        related_evidence_ids: Optional[List[int]] = None,
        signature: Optional[str] = None,
    ) -> EvidenceValidationResult:
        format_result = await self._validate_format(evidence)
        completeness_result = await self._check_completeness(evidence, related_evidence_ids, signature)
        compliance_result = await self._check_compliance(evidence)

        all_errors = format_result.errors + completeness_result.errors + compliance_result.errors
        overall_valid = format_result.valid and completeness_result.valid and compliance_result.valid

        format_score = 30 if format_result.valid else sum([
            10 if format_result.extension_valid else 0,
            5 if format_result.mime_valid else 0,
            10 if format_result.size_valid else 0,
            5 if format_result.file_header_valid else 0,
        ])
        completeness_score = 35 if completeness_result.valid else sum([
            15 if completeness_result.required_fields_present else 0,
            10 if completeness_result.signature_valid else 0,
            5 if completeness_result.hash_valid else 0,
            5 if completeness_result.related_evidences_complete else 0,
        ])
        compliance_score = 35 if compliance_result.valid else sum([
            15 if not compliance_result.sensitive_words_found else 0,
            15 if compliance_result.rule_matched else 0,
            5 if not compliance_result.classified_content_found else 0,
        ])
        overall_score = format_score + completeness_score + compliance_score

        return EvidenceValidationResult(
            format_valid=format_result.valid,
            completeness_valid=completeness_result.valid,
            compliance_valid=compliance_result.valid,
            overall_valid=overall_valid,
            overall_score=overall_score,
            format_result=format_result,
            completeness_result=completeness_result,
            compliance_result=compliance_result,
            all_errors=all_errors,
        )

    async def _validate_format(self, evidence: Evidence) -> FormatValidationResult:
        errors: List[ValidationErrorDetail] = []
        actual_extension = None
        actual_mime = None

        extension_valid = True
        if evidence.file_name:
            file_ext = os.path.splitext(evidence.file_name)[1].lower()
            rule = EVIDENCE_RULES.get(evidence.evidence_type, EVIDENCE_RULES[EvidenceType.OTHER])
            if file_ext not in rule['allowed_formats'] and file_ext not in settings.allowed_extensions_list:
                extension_valid = False
                errors.append(ValidationErrorDetail(
                    field="file_name",
                    error_code="INVALID_EXTENSION",
                    error_message=f"文件扩展名 {file_ext} 不被支持",
                    suggestion=f"请使用以下格式之一: {', '.join(rule['allowed_formats'])}"
                ))

        mime_valid = True
        if evidence.mime_type and evidence.file_name:
            expected_mime, _ = mimetypes.guess_type(evidence.file_name)
            if expected_mime and expected_mime != evidence.mime_type:
                mime_valid = False
                errors.append(ValidationErrorDetail(
                    field="mime_type",
                    error_code="MIME_MISMATCH",
                    error_message=f"MIME类型 {evidence.mime_type} 与文件扩展名不匹配，应为 {expected_mime}",
                    suggestion="请确保文件内容与扩展名一致"
                ))
                actual_mime = expected_mime

        size_valid = True
        if evidence.file_size:
            rule = EVIDENCE_RULES.get(evidence.evidence_type, EVIDENCE_RULES[EvidenceType.OTHER])
            max_size = rule['max_size_mb'] * 1024 * 1024
            if evidence.file_size > max_size:
                size_valid = False
                errors.append(ValidationErrorDetail(
                    field="file_size",
                    error_code="FILE_TOO_LARGE",
                    error_message=f"文件大小 {evidence.file_size / 1024 / 1024:.2f}MB 超过限制 {rule['max_size_mb']}MB",
                    suggestion="请压缩文件后重新上传"
                ))
            elif evidence.file_size > settings.MAX_FILE_SIZE:
                size_valid = False
                errors.append(ValidationErrorDetail(
                    field="file_size",
                    error_code="FILE_TOO_LARGE",
                    error_message=f"文件大小超过系统限制 {settings.MAX_FILE_SIZE / 1024 / 1024}MB",
                    suggestion="请压缩文件后重新上传"
                ))

        file_header_valid = True
        if evidence.file_path and os.path.exists(evidence.file_path):
            detected_ext = self._detect_file_type(evidence.file_path)
            if detected_ext and evidence.file_name:
                file_ext = os.path.splitext(evidence.file_name)[1].lower()
                if isinstance(detected_ext, list):
                    if file_ext not in detected_ext:
                        file_header_valid = False
                        actual_extension = detected_ext[0]
                elif detected_ext != file_ext:
                    file_header_valid = False
                    actual_extension = detected_ext
                if not file_header_valid:
                    errors.append(ValidationErrorDetail(
                        field="file_path",
                        error_code="FILE_HEADER_MISMATCH",
                        error_message=f"文件头检测显示实际格式为 {actual_extension}，与声明的 {file_ext} 不符",
                        suggestion="请确保文件内容与扩展名一致，禁止修改扩展名伪造文件类型"
                    ))

        return FormatValidationResult(
            valid=extension_valid and mime_valid and size_valid and file_header_valid,
            extension_valid=extension_valid,
            mime_valid=mime_valid,
            size_valid=size_valid,
            file_header_valid=file_header_valid,
            actual_extension=actual_extension,
            actual_mime=actual_mime,
            errors=errors,
        )

    def _detect_file_type(self, file_path: str) -> Optional[str]:
        try:
            with open(file_path, 'rb') as f:
                header = f.read(32)
            for signature, file_type in FILE_HEADER_SIGNATURES.items():
                if header.startswith(signature):
                    return file_type
        except Exception:
            pass
        return None

    async def _check_completeness(
        self,
        evidence: Evidence,
        related_evidence_ids: Optional[List[int]] = None,
        signature: Optional[str] = None,
    ) -> CompletenessCheckResult:
        errors: List[ValidationErrorDetail] = []
        missing_fields: List[str] = []
        missing_related: List[int] = []

        rule = EVIDENCE_RULES.get(evidence.evidence_type, EVIDENCE_RULES[EvidenceType.OTHER])
        required_fields = rule['required_fields']
        for field in required_fields:
            value = getattr(evidence, field, None)
            if value is None or (isinstance(value, str) and not value.strip()):
                missing_fields.append(field)

        required_fields_present = len(missing_fields) == 0
        if not required_fields_present:
            errors.append(ValidationErrorDetail(
                field="required_fields",
                error_code="MISSING_REQUIRED_FIELDS",
                error_message=f"缺少必填字段: {', '.join(missing_fields)}",
                suggestion="请完整填写所有必填字段"
            ))

        signature_valid = True
        if signature:
            signature_valid = self._verify_signature(evidence, signature)
            if not signature_valid:
                errors.append(ValidationErrorDetail(
                    field="signature",
                    error_code="INVALID_SIGNATURE",
                    error_message="数字签名验证失败",
                    suggestion="请检查签名是否正确，或使用正确的私钥重新签名"
                ))

        hash_valid = True
        if evidence.file_hash and evidence.file_path and os.path.exists(evidence.file_path):
            calculated_hash = self._calculate_file_hash(evidence.file_path)
            if calculated_hash != evidence.file_hash:
                hash_valid = False
                errors.append(ValidationErrorDetail(
                    field="file_hash",
                    error_code="HASH_MISMATCH",
                    error_message="文件哈希校验失败，文件可能已被篡改",
                    suggestion="请重新上传原始文件并提供正确的哈希值"
                ))

        related_evidences_complete = True
        if related_evidence_ids:
            for evidence_id in related_evidence_ids:
                result = await self.db.execute(select(Evidence).where(Evidence.id == evidence_id))
                if not result.scalar_one_or_none():
                    missing_related.append(evidence_id)
                    related_evidences_complete = False
            if not related_evidences_complete:
                errors.append(ValidationErrorDetail(
                    field="related_evidence_ids",
                    error_code="MISSING_RELATED_EVIDENCES",
                    error_message=f"关联证据不存在: {', '.join(map(str, missing_related))}",
                    suggestion="请先提交关联证据，或检查证据ID是否正确"
                ))

        return CompletenessCheckResult(
            valid=required_fields_present and signature_valid and hash_valid and related_evidences_complete,
            required_fields_present=required_fields_present,
            signature_valid=signature_valid,
            hash_valid=hash_valid,
            related_evidences_complete=related_evidences_complete,
            missing_fields=missing_fields,
            missing_related_evidences=missing_related,
            errors=errors,
        )

    def _verify_signature(self, evidence: Evidence, signature: str) -> bool:
        try:
            content = f"{evidence.title}|{evidence.case_id}|{evidence.submitted_at.isoformat() if evidence.submitted_at else ''}"
            expected_hash = hashlib.sha256(content.encode()).hexdigest()
            return signature == expected_hash
        except Exception:
            return False

    def _calculate_file_hash(self, file_path: str) -> str:
        sha256_hash = hashlib.sha256()
        with open(file_path, "rb") as f:
            for byte_block in iter(lambda: f.read(4096), b""):
                sha256_hash.update(byte_block)
        return sha256_hash.hexdigest()

    async def _check_compliance(self, evidence: Evidence) -> ComplianceCheckResult:
        errors: List[ValidationErrorDetail] = []
        found_sensitive_words: List[str] = []
        matched_rules: List[str] = []
        classified_flags: List[str] = []

        content = f"{evidence.title or ''} {evidence.description or ''}"
        for word in SENSITIVE_WORDS:
            if word in content:
                found_sensitive_words.append(word)

        sensitive_words_found = len(found_sensitive_words) > 0
        if sensitive_words_found:
            errors.append(ValidationErrorDetail(
                field="content",
                error_code="SENSITIVE_CONTENT",
                error_message=f"检测到敏感词: {', '.join(found_sensitive_words)}",
                suggestion="请删除或脱敏敏感内容后重新提交"
            ))

        rule_matched = True
        template = await self._get_matching_template(evidence)
        if template:
            matched_rules.append(f"使用模板: {template.name}")
            if template.required_fields:
                for field, requirements in template.required_fields.items():
                    value = getattr(evidence, field, None)
                    if requirements.get('required') and not value:
                        rule_matched = False
                        matched_rules.append(f"不符合模板要求: {field} 为必填字段")

        content_lower = content.lower()
        for pattern in ['secret', 'classified', 'confidential', '绝密', '机密']:
            if pattern in content_lower:
                classified_flags.append(pattern)

        classified_content_found = len(classified_flags) > 0
        if classified_content_found:
            errors.append(ValidationErrorDetail(
                field="content",
                error_code="CLASSIFIED_CONTENT",
                error_message=f"检测到可能的涉密内容标识: {', '.join(classified_flags)}",
                suggestion="请确认内容是否涉及国家秘密，如涉及请按涉密程序处理"
            ))

        return ComplianceCheckResult(
            valid=not sensitive_words_found and rule_matched and not classified_content_found,
            sensitive_words_found=sensitive_words_found,
            rule_matched=rule_matched,
            classified_content_found=classified_content_found,
            sensitive_words=found_sensitive_words,
            matched_rules=matched_rules,
            classified_flags=classified_flags,
            errors=errors,
        )

    async def _get_matching_template(self, evidence: Evidence) -> Optional[EvidenceTemplate]:
        result = await self.db.execute(
            select(EvidenceTemplate).where(
                EvidenceTemplate.evidence_type == evidence.evidence_type,
                EvidenceTemplate.is_active == True
            )
        )
        return result.scalars().first()

    async def check_auto_reject(
        self,
        evidence: Evidence,
        validation_result: EvidenceValidationResult,
    ) -> EvidenceAutoRejectResult:
        if validation_result.overall_valid:
            return EvidenceAutoRejectResult(
                rejected=False,
                reason="",
                correction_requirements=[],
                correction_deadline=datetime.utcnow(),
            )

        rejection_threshold = 60
        if validation_result.overall_score >= rejection_threshold:
            return EvidenceAutoRejectResult(
                rejected=False,
                reason="",
                correction_requirements=[],
                correction_deadline=datetime.utcnow(),
            )

        correction_requirements: List[CorrectionRequirement] = []
        error_messages: List[str] = []

        for error in validation_result.all_errors:
            correction_requirements.append(CorrectionRequirement(
                field=error.field,
                requirement=error.suggestion or "请修正该字段",
                reason=error.error_message,
            ))
            error_messages.append(f"{error.field}: {error.error_message}")

        default_deadline = datetime.utcnow() + timedelta(days=7)
        correction_deadline = evidence.correction_deadline or default_deadline

        return EvidenceAutoRejectResult(
            rejected=True,
            reason=f"证据校验未通过，共发现 {len(validation_result.all_errors)} 项问题: {'; '.join(error_messages[:3])}",
            correction_requirements=correction_requirements,
            correction_deadline=correction_deadline,
        )

    def _format_correction_requirements(self, auto_reject_result: EvidenceAutoRejectResult) -> str:
        lines = [f"补正期限: {auto_reject_result.correction_deadline.strftime('%Y-%m-%d %H:%M:%S')}", ""]
        for i, req in enumerate(auto_reject_result.correction_requirements, 1):
            lines.append(f"{i}. 字段 [{req.field}]:")
            lines.append(f"   问题: {req.reason}")
            lines.append(f"   要求: {req.requirement}")
            if req.examples:
                lines.append(f"   示例: {', '.join(req.examples)}")
            lines.append("")
        return "\n".join(lines)

    async def review_evidence(self, review_data: EvidenceReview) -> Evidence:
        result = await self.db.execute(select(Evidence).where(Evidence.id == review_data.evidence_id))
        evidence = result.scalar_one_or_none()
        if not evidence:
            raise ValueError(f"证据 {review_data.evidence_id} 不存在")

        evidence.status = review_data.review_result
        evidence.reviewed_by = review_data.reviewer_id
        evidence.reviewed_at = datetime.utcnow()

        if review_data.review_comments:
            existing_meta = evidence.extra_data or {}
            existing_meta['review_comments'] = review_data.review_comments
            evidence.extra_data = existing_meta

        if review_data.review_result == EvidenceStatus.NEEDS_CORRECTION:
            evidence.correction_requirements = review_data.correction_requirements
            evidence.correction_deadline = review_data.correction_deadline or (datetime.utcnow() + timedelta(days=7))
            if evidence.correction_count is None:
                evidence.correction_count = 0
        elif review_data.review_result == EvidenceStatus.ACCEPTED:
            evidence.admissibility = review_data.admissibility
            evidence.admissibility_reason = review_data.admissibility_reason
            evidence.admitted_at = datetime.utcnow()

        await self._create_audit_log(evidence.id, "review", review_data.reviewer_id, {
            "review_result": review_data.review_result,
            "review_comments": review_data.review_comments,
            "auto_reject": review_data.auto_reject,
        })

        await self.db.commit()
        await self.db.refresh(evidence)
        return evidence

    async def submit_correction(self, correction_data: EvidenceCorrectionSubmit) -> Evidence:
        result = await self.db.execute(select(Evidence).where(Evidence.id == correction_data.evidence_id))
        evidence = result.scalar_one_or_none()
        if not evidence:
            raise ValueError(f"证据 {correction_data.evidence_id} 不存在")

        if evidence.status != EvidenceStatus.NEEDS_CORRECTION:
            raise ValueError(f"证据状态为 {evidence.status}，不能提交补正")

        if evidence.correction_deadline and datetime.utcnow() > evidence.correction_deadline:
            evidence.status = EvidenceStatus.WITHDRAWN
            await self._create_audit_log(evidence.id, "expired", None, {
                "reason": "补正期限已过，证据自动撤回"
            })
            await self.db.commit()
            raise ValueError("补正期限已过，证据已自动撤回")

        update_fields = ['title', 'description', 'file_name', 'file_path', 'file_size', 'file_hash', 'file_format', 'mime_type']
        for field in update_fields:
            value = getattr(correction_data, field, None)
            if value is not None:
                setattr(evidence, field, value)

        evidence.status = EvidenceStatus.CORRECTED
        evidence.corrected_at = datetime.utcnow()
        evidence.correction_count = (evidence.correction_count or 0) + 1

        submit_data = EvidenceSubmit(
            case_id=evidence.case_id,
            evidence_type=evidence.evidence_type,
            title=evidence.title,
            description=evidence.description,
            file_name=evidence.file_name,
            file_path=evidence.file_path,
            file_size=evidence.file_size,
            file_hash=evidence.file_hash,
            file_format=evidence.file_format,
            mime_type=evidence.mime_type,
            metadata=evidence.extra_data,
            signature=correction_data.signature,
        )
        validation_result = await self.validate_evidence(evidence, None, correction_data.signature)
        evidence.format_valid = validation_result.format_valid
        evidence.completeness_valid = validation_result.completeness_valid
        evidence.compliance_valid = validation_result.compliance_valid
        evidence.overall_score = validation_result.overall_score
        evidence.validation_errors = [e.model_dump(mode='json') for e in validation_result.all_errors]

        if validation_result.overall_valid:
            evidence.status = EvidenceStatus.UNDER_REVIEW
        else:
            auto_reject_result = await self.check_auto_reject(evidence, validation_result)
            if auto_reject_result.rejected:
                evidence.status = EvidenceStatus.NEEDS_CORRECTION
                evidence.correction_requirements = self._format_correction_requirements(auto_reject_result)
                evidence.correction_deadline = auto_reject_result.correction_deadline

        await self._create_audit_log(evidence.id, "correction_submit", evidence.submitter_id, {
            "correction_remarks": correction_data.correction_remarks,
            "validation_result": validation_result.model_dump(),
        })

        await self.db.commit()
        await self.db.refresh(evidence)
        return evidence

    async def set_correction_deadline(self, evidence_id: int, deadline: datetime, reviewer_id: int) -> Evidence:
        result = await self.db.execute(select(Evidence).where(Evidence.id == evidence_id))
        evidence = result.scalar_one_or_none()
        if not evidence:
            raise ValueError(f"证据 {evidence_id} 不存在")

        evidence.correction_deadline = deadline
        evidence.status = EvidenceStatus.NEEDS_CORRECTION

        await self._create_audit_log(evidence.id, "set_deadline", reviewer_id, {
            "new_deadline": deadline.isoformat(),
        })

        await self.db.commit()
        await self.db.refresh(evidence)
        return evidence

    async def get_evidence(self, evidence_id: int) -> Optional[Evidence]:
        result = await self.db.execute(select(Evidence).where(Evidence.id == evidence_id))
        return result.scalar_one_or_none()

    async def list_evidences(
        self,
        case_id: Optional[int] = None,
        status: Optional[EvidenceStatus] = None,
        evidence_type: Optional[EvidenceType] = None,
        submitter_id: Optional[int] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[int, List[Evidence]]:
        query = select(Evidence)
        if case_id:
            query = query.where(Evidence.case_id == case_id)
        if status:
            query = query.where(Evidence.status == status)
        if evidence_type:
            query = query.where(Evidence.evidence_type == evidence_type)
        if submitter_id:
            query = query.where(Evidence.submitter_id == submitter_id)

        count_result = await self.db.execute(select(func.count()).select_from(query.subquery()))
        total = count_result.scalar_one()

        query = query.order_by(Evidence.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        result = await self.db.execute(query)
        items = result.scalars().all()

        return total, list(items)

    async def get_deadline_reminders(self, hours_before: int = 24) -> List[Dict[str, Any]]:
        now = datetime.utcnow()
        deadline_threshold = now + timedelta(hours=hours_before)

        result = await self.db.execute(
            select(Evidence).where(
                Evidence.status == EvidenceStatus.NEEDS_CORRECTION,
                Evidence.correction_deadline.isnot(None),
                Evidence.correction_deadline > now,
                Evidence.correction_deadline <= deadline_threshold,
            )
        )
        evidences = result.scalars().all()

        reminders = []
        for evidence in evidences:
            remaining = evidence.correction_deadline - now
            reminders.append({
                "evidence_id": evidence.id,
                "title": evidence.title,
                "case_id": evidence.case_id,
                "deadline": evidence.correction_deadline,
                "remaining_hours": remaining.total_seconds() / 3600,
                "correction_count": evidence.correction_count or 0,
            })
        return reminders

    async def withdraw_overdue_evidences(self) -> List[Evidence]:
        now = datetime.utcnow()
        result = await self.db.execute(
            select(Evidence).where(
                Evidence.status == EvidenceStatus.NEEDS_CORRECTION,
                Evidence.correction_deadline.isnot(None),
                Evidence.correction_deadline <= now,
            )
        )
        evidences = result.scalars().all()

        withdrawn = []
        for evidence in evidences:
            evidence.status = EvidenceStatus.WITHDRAWN
            existing_meta = evidence.extra_data or {}
            existing_meta['withdraw_reason'] = f"补正期限已过（{evidence.correction_deadline}），自动撤回"
            evidence.extra_data = existing_meta

            await self._create_audit_log(evidence.id, "auto_withdraw", None, {
                "reason": "补正期限已过，自动撤回",
                "deadline": evidence.correction_deadline.isoformat(),
            })
            withdrawn.append(evidence)

        if withdrawn:
            await self.db.commit()

        return withdrawn

    async def _generate_submission_number(self) -> str:
        now = datetime.utcnow()
        date_str = now.strftime("%Y%m%d")

        result = await self.db.execute(
            select(func.count(Evidence.id)).where(
                Evidence.submission_number.like(f"EVI{date_str}%")
            )
        )
        count = result.scalar_one() + 1

        return f"EVI{date_str}{count:06d}"

    async def _create_audit_log(
        self,
        evidence_id: int,
        action: str,
        action_by: Optional[int],
        details: Optional[Dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        remarks: Optional[str] = None,
    ) -> None:
        audit_log = EvidenceAuditLog(
            evidence_id=evidence_id,
            action=action,
            action_by=action_by,
            details=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
            remarks=remarks,
        )
        self.db.add(audit_log)
