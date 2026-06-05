from datetime import datetime, date
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
import re
import difflib

from app.models.judgment import (
    Judgment, JudgmentStatus, JudgmentQualityReview,
    LegalReference, CasePrecedent
)
from app.models.case import Case
from app.models.user import User, Judge
from app.schemas.judgment import (
    JudgmentDraftCreate, JudgmentDraftUpdate,
    LawValidationResult, LawValidationDetail,
    CaseConsistencyResult, SimilarCaseComparison,
    DeviationDetectionResult,
    QualityCheckResult, QualityScoreDetail, QualityIssue,
    JudgmentQualityCheckRequest,
    LegalReferenceCreate, LegalReferenceUpdate,
    CasePrecedentCreate, CasePrecedentUpdate,
    CaseSimilarityQuery, CaseSimilarityResult,
    CitedLaw
)
from app.core.config import settings


class JudgmentService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def generate_judgment_number(self, case_id: int) -> str:
        case = await self.db.get(Case, case_id)
        if not case:
            raise ValueError("案件不存在")
        
        current_year = datetime.now().year
        stmt = (
            select(func.count(Judgment.id))
            .where(func.extract('year', Judgment.created_at) == current_year)
        )
        result = await self.db.execute(stmt)
        count = result.scalar() or 0
        sequence = count + 1
        
        case_type_prefix = {
            "civil": "民初",
            "criminal": "刑初",
            "administrative": "行初",
            "commercial": "商初",
            "intellectual_property": "知初",
            "labor": "劳初",
            "marriage_family": "民一初",
            "property": "民三初",
            "contract": "民二初",
            "tort": "民四初"
        }
        prefix = case_type_prefix.get(case.case_type.value if hasattr(case.case_type, 'value') else str(case.case_type), "民初")
        
        return f"({current_year}){prefix}字第{sequence:06d}号"

    async def create_draft(self, request: JudgmentDraftCreate, created_by: int) -> Judgment:
        existing = await self.db.execute(
            select(Judgment).where(Judgment.case_id == request.case_id)
        )
        if existing.scalar_one_or_none():
            raise ValueError("该案件已有判决书草稿")
        
        case = await self.db.get(Case, request.case_id)
        if not case:
            raise ValueError("案件不存在")
        
        judgment_number = request.judgment_number or await self.generate_judgment_number(request.case_id)
        
        judgment = Judgment(
            case_id=request.case_id,
            judgment_number=judgment_number,
            title=request.title,
            status=JudgmentStatus.DRAFT.value,
            main_text=request.main_text,
            case_summary=request.case_summary,
            facts_found=request.facts_found,
            reasons=request.reasons,
            decision=request.decision,
            disposition=request.disposition.model_dump(mode='json') if request.disposition else None,
            cited_laws=[law.model_dump(mode='json') for law in (request.cited_laws or [])],
            cited_case_references=[ref.model_dump(mode='json') for ref in (request.cited_case_references or [])],
            drafted_by=created_by,
            drafted_at=datetime.utcnow(),
            is_public=request.is_public,
            redacted_version=request.redacted_version,
            version=1
        )
        
        self.db.add(judgment)
        await self.db.flush()
        
        return judgment

    async def update_draft(self, judgment_id: int, request: JudgmentDraftUpdate) -> Optional[Judgment]:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            return None
        
        if judgment.status not in [JudgmentStatus.DRAFT.value, JudgmentStatus.QUALITY_CHECK.value]:
            raise ValueError("只有草稿或质量检查状态的判决书可以编辑")
        
        update_data = request.model_dump(exclude_unset=True)
        
        if 'cited_laws' in update_data and update_data['cited_laws'] is not None:
            update_data['cited_laws'] = [law.model_dump(mode='json') if hasattr(law, 'model_dump') else law for law in update_data['cited_laws']]
        if 'cited_case_references' in update_data and update_data['cited_case_references'] is not None:
            update_data['cited_case_references'] = [ref.model_dump(mode='json') if hasattr(ref, 'model_dump') else ref for ref in update_data['cited_case_references']]
        if 'disposition' in update_data and update_data['disposition'] is not None:
            update_data['disposition'] = update_data['disposition'].model_dump(mode='json') if hasattr(update_data['disposition'], 'model_dump') else update_data['disposition']
        
        for key, value in update_data.items():
            if value is not None:
                setattr(judgment, key, value)
        
        judgment.version += 1
        judgment.updated_at = datetime.utcnow()
        
        return judgment

    async def validate_laws(self, judgment_id: int) -> LawValidationResult:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            raise ValueError("判决书不存在")
        
        cited_laws = judgment.cited_laws or []
        result = LawValidationResult()
        
        if not cited_laws:
            result.suggestions.append("判决书未引用任何法律法规")
            return result
        
        result.total_count = len(cited_laws)
        
        for cited_law in cited_laws:
            law_data = CitedLaw(**cited_law) if isinstance(cited_law, dict) else cited_law
            
            detail = LawValidationDetail(
                reference_id=law_data.reference_id or 0,
                title=law_data.title,
                reference_number=law_data.reference_number,
                is_valid=True,
                status="valid",
                issues=[]
            )
            
            if law_data.reference_id:
                legal_ref = await self.db.get(LegalReference, law_data.reference_id)
                if legal_ref:
                    detail.reference_id = legal_ref.id
                    detail.is_valid = legal_ref.is_valid
                    detail.status = legal_ref.status or "valid"
                    detail.expiry_date = legal_ref.expiry_date
                    
                    if legal_ref.amendments and len(legal_ref.amendments) > 0:
                        detail.has_amendment = True
                        latest_amendment = legal_ref.amendments[-1]
                        detail.latest_version = latest_amendment.get('version', str(legal_ref.version))
                    
                    if not legal_ref.is_valid:
                        result.invalid_count += 1
                        detail.issues.append("该法规已失效")
                        if legal_ref.status == "expired":
                            result.expired_count += 1
                            detail.issues.append("该法规已过有效期")
                        elif legal_ref.status == "repealed":
                            detail.issues.append("该法规已被废止")
                    
                    if detail.has_amendment:
                        result.amended_count += 1
                        detail.issues.append(f"该法规已修订，最新版本为{detail.latest_version}")
                    
                    if detail.expiry_date and detail.expiry_date < date.today():
                        result.expired_count += 1
                        detail.issues.append("该法规已过有效期")
                else:
                    detail.is_valid = False
                    detail.status = "not_found"
                    detail.issues.append("未找到对应的法规记录")
                    result.invalid_count += 1
            else:
                detail.is_valid = False
                detail.status = "not_linked"
                detail.issues.append("未关联法规库，请确认法规准确性")
                result.invalid_count += 1
            
            if detail.has_amendment:
                result.amended_laws.append(detail)
            if not detail.is_valid or (detail.expiry_date and detail.expiry_date < date.today()):
                result.expired_laws.append(detail)
            
            result.details.append(detail)
        
        result.valid_count = result.total_count - result.invalid_count
        
        if result.invalid_count > 0:
            result.overall_pass = False
            result.suggestions.append(f"发现 {result.invalid_count} 条无效/失效法规，请及时更新")
        
        if result.expired_count > 0:
            result.suggestions.append(f"发现 {result.expired_count} 条已过期法规，请替换为现行有效法规")
        
        if result.amended_count > 0:
            result.suggestions.append(f"发现 {result.amended_count} 条已修订法规，建议使用最新版本")
        
        judgment.laws_validation_result = result.model_dump(mode='json')
        judgment.laws_valid_count = result.valid_count
        judgment.laws_invalid_count = result.invalid_count
        judgment.laws_expired = [law.model_dump(mode='json') for law in result.expired_laws]
        
        return result

    async def find_similar_cases(
        self, 
        judgment_id: int, 
        max_results: int = 10, 
        min_similarity: float = 0.6
    ) -> List[CasePrecedent]:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            raise ValueError("判决书不存在")
        
        case = await self.db.get(Case, judgment.case_id)
        if not case:
            raise ValueError("关联案件不存在")
        
        keywords = case.keywords or []
        case_type = case.case_type.value if hasattr(case.case_type, 'value') else str(case.case_type)
        
        stmt = select(CasePrecedent)
        conditions = []
        
        if case_type:
            conditions.append(CasePrecedent.case_type == case_type)
        
        if keywords:
            keyword_conditions = []
            for keyword in keywords:
                keyword_conditions.append(
                    func.array_to_string(CasePrecedent.keywords, ',').ilike(f"%{keyword}%")
                )
                keyword_conditions.append(CasePrecedent.title.ilike(f"%{keyword}%"))
                keyword_conditions.append(CasePrecedent.facts.ilike(f"%{keyword}%"))
            if keyword_conditions:
                conditions.append(or_(*keyword_conditions))
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        stmt = stmt.order_by(CasePrecedent.judgment_date.desc()).limit(max_results * 2)
        result = await self.db.execute(stmt)
        candidates = result.scalars().all()
        
        scored_cases = []
        for precedent in candidates:
            score = await self.calculate_case_similarity(case, precedent)
            if score >= min_similarity:
                scored_cases.append((score, precedent))
        
        scored_cases.sort(key=lambda x: x[0], reverse=True)
        return [case for _, case in scored_cases[:max_results]]

    async def calculate_case_similarity(self, case: Case, precedent: CasePrecedent) -> float:
        score = 0.0
        max_score = 100.0
        
        case_type = case.case_type.value if hasattr(case.case_type, 'value') else str(case.case_type)
        if case_type and precedent.case_type and case_type == precedent.case_type:
            score += 25.0
        
        case_keywords = set(case.keywords or [])
        precedent_keywords = set(precedent.keywords or [])
        if case_keywords and precedent_keywords:
            intersection = case_keywords & precedent_keywords
            union = case_keywords | precedent_keywords
            if union:
                score += 25.0 * (len(intersection) / len(union))
        
        if case.case_facts and precedent.facts:
            similarity = difflib.SequenceMatcher(None, case.case_facts, precedent.facts).ratio()
            score += 30.0 * similarity
        
        case_legal_issues = set()
        precedent_legal_issues = set(precedent.legal_issues or [])
        if case_legal_issues and precedent_legal_issues:
            intersection = case_legal_issues & precedent_legal_issues
            union = case_legal_issues | precedent_legal_issues
            if union:
                score += 20.0 * (len(intersection) / len(union))
        else:
            score += 10.0
        
        return round(score / max_score, 4)

    async def compare_with_similar_cases(self, judgment_id: int) -> CaseConsistencyResult:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            raise ValueError("判决书不存在")
        
        result = CaseConsistencyResult()
        similar_cases = await self.find_similar_cases(judgment_id)
        
        if not similar_cases:
            result.suggestions.append("未找到相似案例，建议人工审核")
            return result
        
        result.similar_cases_count = len(similar_cases)
        result.matched_cases_count = len(similar_cases)
        
        judgment_disposition = judgment.disposition or {}
        judgment_amount = judgment_disposition.get('amount') if isinstance(judgment_disposition, dict) else None
        judgment_sentence = judgment_disposition.get('sentence') if isinstance(judgment_disposition, dict) else None
        judgment_result = judgment_disposition.get('result') if isinstance(judgment_disposition, dict) else None
        
        direction_matches = []
        sentence_consistencies = []
        damages_consistencies = []
        similarity_scores = []
        
        for precedent in similar_cases:
            similarity = await self.calculate_case_similarity(
                await self.db.get(Case, judgment.case_id), 
                precedent
            )
            similarity_scores.append(similarity)
            
            comparison = SimilarCaseComparison(
                case_precedent_id=precedent.id,
                case_number=precedent.case_number,
                title=precedent.title,
                similarity_score=similarity,
                decision_direction_match=True,
                decision_direction=precedent.decision_direction
            )
            
            if precedent.decision_direction and judgment_result:
                direction_match = (
                    (precedent.decision_direction == "支持" and "支持" in str(judgment_result)) or
                    (precedent.decision_direction == "驳回" and "驳回" in str(judgment_result)) or
                    (precedent.decision_direction == "部分支持" and "部分" in str(judgment_result))
                )
                comparison.decision_direction_match = direction_match
                if not direction_match:
                    comparison.direction_deviation = f"类案判决方向：{precedent.decision_direction}，本判决：{judgment_result}"
                    result.major_deviations.append(f"与案例 {precedent.case_number} 判决方向不一致")
                direction_matches.append(1.0 if direction_match else 0.0)
            
            if precedent.damages_amount is not None and judgment_amount is not None:
                if precedent.damages_amount > 0:
                    deviation = abs(judgment_amount - precedent.damages_amount) / precedent.damages_amount * 100
                    comparison.damages_deviation_percent = round(deviation, 2)
                    comparison.damages_comparison = {
                        "current_amount": judgment_amount,
                        "precedent_amount": precedent.damages_amount,
                        "deviation_percent": deviation
                    }
                    consistency = max(0, 100 - deviation) / 100
                    damages_consistencies.append(consistency)
                    if deviation > 30:
                        result.major_deviations.append(
                            f"与案例 {precedent.case_number} 赔偿金额偏差{deviation:.1f}%，"
                            f"类案：{precedent.damages_amount}元，本判决：{judgment_amount}元"
                        )
            
            if precedent.sentence and judgment_sentence:
                current_months = await self._parse_sentence_to_months(judgment_sentence)
                precedent_months = await self._parse_sentence_to_months(precedent.sentence)
                
                if current_months and precedent_months and precedent_months > 0:
                    deviation = abs(current_months - precedent_months) / precedent_months * 100
                    comparison.sentence_deviation_percent = round(deviation, 2)
                    comparison.sentence_comparison = {
                        "current_sentence": judgment_sentence,
                        "precedent_sentence": precedent.sentence,
                        "current_months": current_months,
                        "precedent_months": precedent_months,
                        "deviation_percent": deviation
                    }
                    consistency = max(0, 100 - deviation) / 100
                    sentence_consistencies.append(consistency)
                    if deviation > 30:
                        result.major_deviations.append(
                            f"与案例 {precedent.case_number} 量刑偏差{deviation:.1f}%，"
                            f"类案：{precedent.sentence}，本判决：{judgment_sentence}"
                        )
            
            result.comparisons.append(comparison)
        
        if similarity_scores:
            result.avg_similarity_score = round(sum(similarity_scores) / len(similarity_scores), 4)
        if direction_matches:
            result.decision_direction_consistency = round(sum(direction_matches) / len(direction_matches), 4)
        if sentence_consistencies:
            result.sentence_consistency = round(sum(sentence_consistencies) / len(sentence_consistencies), 4)
        if damages_consistencies:
            result.damages_consistency = round(sum(damages_consistencies) / len(damages_consistencies), 4)
        
        scores = [result.decision_direction_consistency, result.sentence_consistency, result.damages_consistency]
        scores = [s for s in scores if s > 0]
        if scores:
            result.overall_consistency_score = round(sum(scores) / len(scores), 4)
        
        if result.overall_consistency_score < 0.7:
            result.suggestions.append("与类案一致性较低，建议重点复核判决理由和裁量幅度")
        
        if result.major_deviations:
            result.suggestions.append(f"发现 {len(result.major_deviations)} 项重大偏差，需详细说明差异原因")
        
        judgment.case_consistency_result = result.model_dump(mode='json')
        judgment.similar_cases = [
            {"id": c.case_precedent_id, "case_number": c.case_number, "title": c.title}
            for c in result.comparisons
        ]
        
        return result

    async def _parse_sentence_to_months(self, sentence: str) -> Optional[int]:
        if not sentence:
            return None
        
        years_match = re.search(r'(\d+)\s*年', sentence)
        months_match = re.search(r'(\d+)\s*个月', sentence)
        days_match = re.search(r'(\d+)\s*日', sentence)
        
        total_months = 0
        if years_match:
            total_months += int(years_match.group(1)) * 12
        if months_match:
            total_months += int(months_match.group(1))
        if days_match:
            total_months += int(days_match.group(1)) / 30
        
        return total_months if total_months > 0 else None

    async def detect_deviation(self, judgment_id: int) -> DeviationDetectionResult:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            raise ValueError("判决书不存在")
        
        result = DeviationDetectionResult(
            threshold_percent=settings.DEVIATION_THRESHOLD if hasattr(settings, 'DEVIATION_THRESHOLD') else 30.0
        )
        
        consistency_result = judgment.case_consistency_result
        if not consistency_result:
            consistency_result = await self.compare_with_similar_cases(judgment_id)
            consistency_data = consistency_result.model_dump(mode='json')
        else:
            consistency_data = consistency_result if isinstance(consistency_result, dict) else consistency_result.model_dump(mode='json')
        
        overall_score = consistency_data.get('overall_consistency_score', 0)
        deviation_score = (1 - overall_score) * 100
        result.deviation_score = round(deviation_score, 2)
        
        if deviation_score > result.threshold_percent:
            result.exceeds_threshold = True
        
        major_deviations = consistency_data.get('major_deviations', [])
        for i, deviation in enumerate(major_deviations):
            area = {"id": i + 1, "description": deviation}
            if "赔偿" in deviation:
                area["area"] = "damages"
            elif "量刑" in deviation or "刑期" in deviation:
                area["area"] = "sentence"
            elif "方向" in deviation:
                area["area"] = "decision_direction"
            else:
                area["area"] = "other"
            result.deviation_areas.append(area)
        
        law_validation = judgment.laws_validation_result or {}
        if isinstance(law_validation, dict):
            invalid_count = law_validation.get('invalid_count', 0)
            total_count = law_validation.get('total_count', 0)
            if total_count > 0 and invalid_count / total_count > 0.3:
                result.deviation_areas.append({
                    "id": len(result.deviation_areas) + 1,
                    "area": "legal_reference",
                    "description": f"法规引用失效率达{invalid_count/total_count*100:.1f}%，超过30%"
                })
                result.deviation_score += 10
        
        if result.exceeds_threshold or result.deviation_score > result.threshold_percent:
            result.needs_senior_review = True
            reasons = []
            if result.deviation_score > result.threshold_percent:
                reasons.append(f"与类案整体偏差{result.deviation_score:.1f}%，超过{result.threshold_percent}%阈值")
            if result.deviation_areas:
                reasons.append(f"存在{len(result.deviation_areas)}项偏差问题需要复核")
            result.senior_review_reason = "；".join(reasons)
        
        judgment.deviation_score = result.deviation_score
        judgment.needs_senior_review = result.needs_senior_review
        judgment.senior_review_reason = result.senior_review_reason
        
        return result

    async def check_quality(
        self, 
        judgment_id: int, 
        request: JudgmentQualityCheckRequest,
        checked_by: int
    ) -> QualityCheckResult:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            raise ValueError("判决书不存在")
        
        result = QualityCheckResult()
        scores = QualityScoreDetail()
        
        if request.check_format:
            format_score, format_issues = await self._check_format(judgment)
            scores.format_score = format_score
            result.format_issues = format_issues
            result.issues.extend(format_issues)
        
        if request.check_law_accuracy:
            law_score, law_issues = await self._check_law_accuracy(judgment)
            scores.law_accuracy_score = law_score
            result.law_accuracy_issues = law_issues
            result.issues.extend(law_issues)
        
        if request.check_logic:
            logic_score, logic_issues = await self._check_logic(judgment)
            scores.logic_score = logic_score
            result.logic_issues = logic_issues
            result.issues.extend(logic_issues)
        
        if request.check_reasoning:
            reasoning_score, reasoning_issues = await self._check_reasoning(judgment)
            scores.reasoning_score = reasoning_score
            result.reasoning_issues = reasoning_issues
            result.issues.extend(reasoning_issues)
        
        scores.overall_score = round(
            (scores.format_score + scores.law_accuracy_score + 
             scores.logic_score + scores.reasoning_score) / 4, 
            2
        )
        result.scores = scores
        
        if scores.overall_score >= 80 and not result.issues:
            result.is_approved = True
        
        if scores.overall_score < 60:
            result.suggestions.append("综合评分低于60分，需全面修改")
        elif scores.overall_score < 80:
            result.suggestions.append("综合评分在60-80分之间，建议针对问题进行修改")
        
        for issue in result.issues:
            if issue.severity == "critical":
                result.suggestions.append(f"存在严重问题：{issue.description}，必须修改")
        
        judgment.quality_check_result = result.model_dump(mode='json')
        judgment.quality_issues = [issue.model_dump(mode='json') for issue in result.issues]
        judgment.quality_checked_by = checked_by
        judgment.quality_checked_at = datetime.utcnow()
        judgment.status = JudgmentStatus.QUALITY_CHECK.value
        
        review = JudgmentQualityReview(
            judgment_id=judgment_id,
            reviewer_id=checked_by,
            review_type="quality_check",
            format_score=scores.format_score,
            law_accuracy_score=scores.law_accuracy_score,
            logic_score=scores.logic_score,
            reasoning_score=scores.reasoning_score,
            overall_score=scores.overall_score,
            issues_found=[issue.model_dump(mode='json') for issue in result.issues],
            suggestions="；".join(result.suggestions),
            is_approved=result.is_approved
        )
        self.db.add(review)
        
        return result

    async def _check_format(self, judgment: Judgment) -> Tuple[float, List[QualityIssue]]:
        score = 100.0
        issues = []
        
        if not judgment.judgment_number:
            score -= 15
            issues.append(QualityIssue(
                category="format",
                severity="major",
                description="缺少判决书编号",
                location="header",
                suggestion="请补充判决书编号"
            ))
        
        if not judgment.title:
            score -= 10
            issues.append(QualityIssue(
                category="format",
                severity="major",
                description="缺少判决书标题",
                location="header",
                suggestion="请补充判决书标题"
            ))
        
        if not judgment.case_summary:
            score -= 10
            issues.append(QualityIssue(
                category="format",
                severity="minor",
                description="缺少案件概要部分",
                location="case_summary",
                suggestion="建议补充案件概要"
            ))
        
        if not judgment.facts_found:
            score -= 15
            issues.append(QualityIssue(
                category="format",
                severity="major",
                description="缺少查明事实部分",
                location="facts_found",
                suggestion="请补充查明事实部分"
            ))
        
        if not judgment.reasons:
            score -= 20
            issues.append(QualityIssue(
                category="format",
                severity="critical",
                description="缺少判决理由部分",
                location="reasons",
                suggestion="必须补充判决理由部分"
            ))
        
        if not judgment.decision:
            score -= 20
            issues.append(QualityIssue(
                category="format",
                severity="critical",
                description="缺少判决主文部分",
                location="decision",
                suggestion="必须补充判决主文部分"
            ))
        
        cited_laws = judgment.cited_laws or []
        if not cited_laws:
            score -= 10
            issues.append(QualityIssue(
                category="format",
                severity="minor",
                description="未引用任何法律法规",
                location="cited_laws",
                suggestion="建议引用相关法律法规"
            ))
        
        return max(0, round(score, 2)), issues

    async def _check_law_accuracy(self, judgment: Judgment) -> Tuple[float, List[QualityIssue]]:
        score = 100.0
        issues = []
        
        law_validation = judgment.laws_validation_result
        if not law_validation:
            try:
                await self.validate_laws(judgment.id)
                law_validation = judgment.laws_validation_result or {}
            except Exception:
                law_validation = {}
        
        law_data = law_validation if isinstance(law_validation, dict) else law_validation.model_dump()
        
        invalid_count = law_data.get('invalid_count', 0)
        expired_count = law_data.get('expired_count', 0)
        amended_count = law_data.get('amended_count', 0)
        total_count = law_data.get('total_count', 0)
        
        if total_count > 0:
            score -= invalid_count * 20
            score -= expired_count * 15
            score -= amended_count * 5
        
        expired_laws = law_data.get('expired_laws', [])
        for law in expired_laws:
            law_title = law.get('title', '未知法规') if isinstance(law, dict) else getattr(law, 'title', '未知法规')
            issues.append(QualityIssue(
                category="law_accuracy",
                severity="critical",
                description=f"引用了已失效的法规：{law_title}",
                location="cited_laws",
                suggestion="请替换为现行有效法规"
            ))
        
        amended_laws = law_data.get('amended_laws', [])
        for law in amended_laws:
            law_title = law.get('title', '未知法规') if isinstance(law, dict) else getattr(law, 'title', '未知法规')
            issues.append(QualityIssue(
                category="law_accuracy",
                severity="minor",
                description=f"引用的法规已修订：{law_title}",
                location="cited_laws",
                suggestion="建议使用最新版本法规"
            ))
        
        return max(0, round(score, 2)), issues

    async def _check_logic(self, judgment: Judgment) -> Tuple[float, List[QualityIssue]]:
        score = 100.0
        issues = []
        
        if judgment.facts_found and judgment.reasons:
            facts_len = len(judgment.facts_found)
            reasons_len = len(judgment.reasons)
            
            if facts_len > 0 and reasons_len < facts_len * 0.3:
                score -= 20
                issues.append(QualityIssue(
                    category="logic",
                    severity="major",
                    description="判决理由过于简略，与事实部分比例失衡",
                    location="reasons",
                    suggestion="建议充实判决理由，详细说明事实认定和法律适用的逻辑关系"
                ))
        
        if judgment.reasons and judgment.decision:
            if "本院认为" not in judgment.reasons and "综上所述" not in judgment.reasons:
                score -= 10
                issues.append(QualityIssue(
                    category="logic",
                    severity="minor",
                    description="判决理由部分缺少规范的论述结构",
                    location="reasons",
                    suggestion="建议使用'本院认为'、'综上所述'等规范表述"
                ))
        
        cited_laws = judgment.cited_laws or []
        if cited_laws and judgment.reasons:
            for law in cited_laws:
                law_title = law.get('title', '') if isinstance(law, dict) else getattr(law, 'title', '')
                if law_title and law_title not in judgment.reasons:
                    score -= 5
                    issues.append(QualityIssue(
                        category="logic",
                        severity="minor",
                        description=f"引用的法规《{law_title}》未在判决理由中具体适用说明",
                        location="reasons",
                        suggestion="建议在判决理由中说明该法规的具体适用"
                    ))
        
        return max(0, round(score, 2)), issues

    async def _check_reasoning(self, judgment: Judgment) -> Tuple[float, List[QualityIssue]]:
        score = 100.0
        issues = []
        
        if not judgment.reasons or len(judgment.reasons) < 100:
            score -= 30
            issues.append(QualityIssue(
                category="reasoning",
                severity="critical",
                description="判决理由过于简单，未能充分说理",
                location="reasons",
                suggestion="应当围绕争议焦点，从事实认定、证据采信、法律适用等方面充分说理"
            ))
        elif len(judgment.reasons) < 300:
            score -= 15
            issues.append(QualityIssue(
                category="reasoning",
                severity="major",
                description="判决理由不够充分",
                location="reasons",
                suggestion="建议进一步充实说理内容"
            ))
        
        if judgment.reasons:
            vague_expressions = ["根据相关规定", "依据有关法律", "酌情"]
            for expr in vague_expressions:
                if expr in judgment.reasons:
                    score -= 5
                    issues.append(QualityIssue(
                        category="reasoning",
                        severity="minor",
                        description=f"使用了模糊表述：'{expr}'",
                        location="reasons",
                        suggestion="建议明确具体法律条款或事实依据"
                    ))
        
        if judgment.case_consistency_result:
            consistency_data = judgment.case_consistency_result if isinstance(judgment.case_consistency_result, dict) else judgment.case_consistency_result.model_dump()
            major_deviations = consistency_data.get('major_deviations', [])
            if major_deviations:
                has_explanation = False
                for deviation in major_deviations:
                    if judgment.reasons and any(keyword in judgment.reasons for keyword in ["差异", "区别", "不同", "特殊"]):
                        has_explanation = True
                        break
                
                if not has_explanation:
                    score -= 20
                    issues.append(QualityIssue(
                        category="reasoning",
                        severity="major",
                        description=f"存在{len(major_deviations)}项类案偏差，但未在判决理由中说明差异原因",
                        location="reasons",
                        suggestion="应当在判决理由中说明与类案存在差异的原因和依据"
                    ))
        
        return max(0, round(score, 2)), issues

    async def submit_for_review(self, judgment_id: int, reviewer_id: int) -> Optional[Judgment]:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            return None
        
        if judgment.status not in [JudgmentStatus.QUALITY_CHECK.value, JudgmentStatus.DRAFT.value]:
            raise ValueError("只有质量检查或草稿状态的判决书可以提交复审")
        
        if judgment.needs_senior_review:
            judgment.status = JudgmentStatus.SENIOR_REVIEW.value
        else:
            judgment.status = JudgmentStatus.REVIEW.value
        
        judgment.reviewed_by = reviewer_id
        judgment.reviewed_at = datetime.utcnow()
        
        return judgment

    async def process_review(
        self, 
        judgment_id: int, 
        reviewer_id: int, 
        review_comments: str, 
        is_approved: bool
    ) -> Optional[Judgment]:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            return None
        
        if judgment.status not in [JudgmentStatus.REVIEW.value, JudgmentStatus.SENIOR_REVIEW.value]:
            raise ValueError("只有待复审状态的判决书可以处理")
        
        judgment.review_comments = review_comments
        judgment.reviewed_by = reviewer_id
        judgment.reviewed_at = datetime.utcnow()
        
        if is_approved:
            if judgment.status == JudgmentStatus.SENIOR_REVIEW.value:
                judgment.senior_reviewed_by = reviewer_id
                judgment.senior_reviewed_at = datetime.utcnow()
                judgment.senior_review_comments = review_comments
                judgment.status = JudgmentStatus.APPROVED.value
            else:
                judgment.status = JudgmentStatus.APPROVED.value
        else:
            judgment.status = JudgmentStatus.DRAFT.value
        
        return judgment

    async def approve_judgment(
        self, 
        judgment_id: int, 
        approver_id: int, 
        approval_comments: Optional[str] = None
    ) -> Optional[Judgment]:
        judgment = await self.db.get(Judgment, judgment_id)
        if not judgment:
            return None
        
        if judgment.status != JudgmentStatus.APPROVED.value:
            raise ValueError("只有已通过复审的判决书可以审核")
        
        judgment.approved_by = approver_id
        judgment.approved_at = datetime.utcnow()
        judgment.status = JudgmentStatus.EFFECTIVE.value
        
        if approval_comments:
            if not judgment.extra_data:
                judgment.extra_data = {}
            judgment.extra_data["approval_comments"] = approval_comments
        
        return judgment

    async def get_judgment_list(
        self,
        skip: int = 0,
        limit: int = 50,
        status: Optional[str] = None,
        case_id: Optional[int] = None,
        drafted_by: Optional[int] = None,
        needs_senior_review: Optional[bool] = None,
        keyword: Optional[str] = None
    ) -> Tuple[int, List[Judgment]]:
        stmt = select(Judgment)
        conditions = []
        
        if status:
            conditions.append(Judgment.status == status)
        if case_id:
            conditions.append(Judgment.case_id == case_id)
        if drafted_by:
            conditions.append(Judgment.drafted_by == drafted_by)
        if needs_senior_review is not None:
            conditions.append(Judgment.needs_senior_review == needs_senior_review)
        if keyword:
            conditions.append(
                or_(
                    Judgment.title.ilike(f"%{keyword}%"),
                    Judgment.judgment_number.ilike(f"%{keyword}%")
                )
            )
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0
        
        stmt = stmt.order_by(Judgment.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()
        
        return total, items

    async def get_judgment_detail(self, judgment_id: int) -> Optional[Judgment]:
        return await self.db.get(Judgment, judgment_id)


class LegalReferenceService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(self, request: LegalReferenceCreate) -> LegalReference:
        existing = await self.db.execute(
            select(LegalReference).where(LegalReference.reference_number == request.reference_number)
        )
        if existing.scalar_one_or_none():
            raise ValueError("该发文字号已存在")
        
        legal_ref = LegalReference(
            **request.model_dump(exclude={'keywords', 'related_references', 'amendments'})
        )
        legal_ref.keywords = request.keywords or []
        legal_ref.related_references = request.related_references or []
        legal_ref.amendments = request.amendments or []
        
        self.db.add(legal_ref)
        await self.db.flush()
        
        return legal_ref

    async def update(self, reference_id: int, request: LegalReferenceUpdate) -> Optional[LegalReference]:
        legal_ref = await self.db.get(LegalReference, reference_id)
        if not legal_ref:
            return None
        
        update_data = request.model_dump(exclude_unset=True)
        
        for key, value in update_data.items():
            setattr(legal_ref, key, value)
        
        legal_ref.version += 1
        legal_ref.updated_at = datetime.utcnow()
        
        return legal_ref

    async def delete(self, reference_id: int) -> bool:
        legal_ref = await self.db.get(LegalReference, reference_id)
        if not legal_ref:
            return False
        
        await self.db.delete(legal_ref)
        return True

    async def get_by_id(self, reference_id: int) -> Optional[LegalReference]:
        return await self.db.get(LegalReference, reference_id)

    async def get_list(
        self,
        skip: int = 0,
        limit: int = 50,
        reference_type: Optional[str] = None,
        category: Optional[str] = None,
        is_valid: Optional[bool] = None,
        keyword: Optional[str] = None
    ) -> Tuple[int, List[LegalReference]]:
        stmt = select(LegalReference)
        conditions = []
        
        if reference_type:
            conditions.append(LegalReference.reference_type == reference_type)
        if category:
            conditions.append(LegalReference.category == category)
        if is_valid is not None:
            conditions.append(LegalReference.is_valid == is_valid)
        if keyword:
            conditions.append(
                or_(
                    LegalReference.title.ilike(f"%{keyword}%"),
                    LegalReference.reference_number.ilike(f"%{keyword}%")
                )
            )
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0
        
        stmt = stmt.order_by(LegalReference.effective_date.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()
        
        return total, items

    async def check_validity(
        self,
        reference_ids: Optional[List[int]] = None,
        reference_numbers: Optional[List[str]] = None,
        titles: Optional[List[str]] = None
    ) -> List[LegalReference]:
        stmt = select(LegalReference)
        conditions = []
        
        if reference_ids:
            conditions.append(LegalReference.id.in_(reference_ids))
        if reference_numbers:
            conditions.append(LegalReference.reference_number.in_(reference_numbers))
        if titles:
            title_conditions = []
            for title in titles:
                title_conditions.append(LegalReference.title.ilike(f"%{title}%"))
            if title_conditions:
                conditions.append(or_(*title_conditions))
        
        if conditions:
            stmt = stmt.where(or_(*conditions))
        
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def update_validity_status(self) -> int:
        today = date.today()
        stmt = (
            select(LegalReference)
            .where(
                and_(
                    LegalReference.expiry_date != None,
                    LegalReference.expiry_date < today,
                    LegalReference.is_valid == True
                )
            )
        )
        result = await self.db.execute(stmt)
        expired_refs = result.scalars().all()
        
        for ref in expired_refs:
            ref.is_valid = False
            ref.status = "expired"
        
        return len(expired_refs)


class CasePrecedentService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(self, request: CasePrecedentCreate) -> CasePrecedent:
        existing = await self.db.execute(
            select(CasePrecedent).where(CasePrecedent.case_number == request.case_number)
        )
        if existing.scalar_one_or_none():
            raise ValueError("该案件编号已存在")
        
        precedent = CasePrecedent(
            **request.model_dump(exclude={'keywords', 'legal_issues', 'cited_laws'})
        )
        precedent.keywords = request.keywords or []
        precedent.legal_issues = request.legal_issues or []
        precedent.cited_laws = request.cited_laws or []
        
        self.db.add(precedent)
        await self.db.flush()
        
        return precedent

    async def update(self, precedent_id: int, request: CasePrecedentUpdate) -> Optional[CasePrecedent]:
        precedent = await self.db.get(CasePrecedent, precedent_id)
        if not precedent:
            return None
        
        update_data = request.model_dump(exclude_unset=True)
        
        for key, value in update_data.items():
            setattr(precedent, key, value)
        
        return precedent

    async def delete(self, precedent_id: int) -> bool:
        precedent = await self.db.get(CasePrecedent, precedent_id)
        if not precedent:
            return False
        
        await self.db.delete(precedent)
        return True

    async def get_by_id(self, precedent_id: int) -> Optional[CasePrecedent]:
        return await self.db.get(CasePrecedent, precedent_id)

    async def get_list(
        self,
        skip: int = 0,
        limit: int = 50,
        case_type: Optional[str] = None,
        court_level: Optional[str] = None,
        is_guidance_case: Optional[bool] = None,
        is_typical_case: Optional[bool] = None,
        keyword: Optional[str] = None
    ) -> Tuple[int, List[CasePrecedent]]:
        stmt = select(CasePrecedent)
        conditions = []
        
        if case_type:
            conditions.append(CasePrecedent.case_type == case_type)
        if court_level:
            conditions.append(CasePrecedent.court_level == court_level)
        if is_guidance_case is not None:
            conditions.append(CasePrecedent.is_guidance_case == is_guidance_case)
        if is_typical_case is not None:
            conditions.append(CasePrecedent.is_typical_case == is_typical_case)
        if keyword:
            conditions.append(
                or_(
                    CasePrecedent.title.ilike(f"%{keyword}%"),
                    CasePrecedent.case_number.ilike(f"%{keyword}%"),
                    func.array_to_string(CasePrecedent.keywords, ',').ilike(f"%{keyword}%")
                )
            )
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0
        
        stmt = stmt.order_by(CasePrecedent.judgment_date.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()
        
        return total, items

    async def find_similar(
        self,
        query: CaseSimilarityQuery,
        current_case: Optional[Case] = None
    ) -> List[CaseSimilarityResult]:
        stmt = select(CasePrecedent)
        conditions = []
        
        if query.case_type:
            conditions.append(CasePrecedent.case_type == query.case_type)
        if query.only_guidance_cases:
            conditions.append(CasePrecedent.is_guidance_case == True)
        
        if query.keywords:
            keyword_conditions = []
            for keyword in query.keywords:
                keyword_conditions.append(
                    func.array_to_string(CasePrecedent.keywords, ',').ilike(f"%{keyword}%")
                )
                keyword_conditions.append(CasePrecedent.title.ilike(f"%{keyword}%"))
                keyword_conditions.append(CasePrecedent.facts.ilike(f"%{keyword}%"))
            if keyword_conditions:
                conditions.append(or_(*keyword_conditions))
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        stmt = stmt.order_by(CasePrecedent.judgment_date.desc()).limit(query.max_results * 3)
        result = await self.db.execute(stmt)
        candidates = result.scalars().all()
        
        results = []
        for precedent in candidates:
            similarity = 0.0
            match_details = {}
            
            if current_case:
                similarity = await self._calculate_similarity(current_case, precedent, query)
            else:
                similarity = await self._calculate_similarity_from_query(precedent, query)
            
            if similarity >= query.min_similarity:
                results.append(CaseSimilarityResult(
                    case_precedent_id=precedent.id,
                    case_number=precedent.case_number,
                    title=precedent.title,
                    similarity_score=round(similarity, 4),
                    match_details=match_details
                ))
        
        results.sort(key=lambda x: x.similarity_score, reverse=True)
        return results[:query.max_results]

    async def _calculate_similarity(
        self, 
        case: Case, 
        precedent: CasePrecedent,
        query: CaseSimilarityQuery
    ) -> float:
        score = 0.0
        max_score = 100.0
        
        case_type = case.case_type.value if hasattr(case.case_type, 'value') else str(case.case_type)
        if case_type and precedent.case_type and case_type == precedent.case_type:
            score += 30.0
        
        case_keywords = set(case.keywords or [])
        query_keywords = set(query.keywords or [])
        precedent_keywords = set(precedent.keywords or [])
        
        all_keywords = case_keywords | query_keywords
        if all_keywords and precedent_keywords:
            intersection = all_keywords & precedent_keywords
            union = all_keywords | precedent_keywords
            if union:
                score += 25.0 * (len(intersection) / len(union))
        
        if case.case_facts and precedent.facts:
            similarity = difflib.SequenceMatcher(None, case.case_facts, precedent.facts).ratio()
            score += 30.0 * similarity
        
        if query.legal_issues:
            query_issues = set(query.legal_issues)
            precedent_issues = set(precedent.legal_issues or [])
            if precedent_issues:
                intersection = query_issues & precedent_issues
                union = query_issues | precedent_issues
                if union:
                    score += 15.0 * (len(intersection) / len(union))
        else:
            score += 7.5
        
        return round(score / max_score, 4)

    async def _calculate_similarity_from_query(
        self,
        precedent: CasePrecedent,
        query: CaseSimilarityQuery
    ) -> float:
        score = 0.0
        max_score = 100.0
        
        if query.case_type and precedent.case_type and query.case_type == precedent.case_type:
            score += 30.0
        
        if query.keywords:
            query_keywords = set(query.keywords)
            precedent_keywords = set(precedent.keywords or [])
            if precedent_keywords:
                intersection = query_keywords & precedent_keywords
                union = query_keywords | precedent_keywords
                if union:
                    score += 30.0 * (len(intersection) / len(union))
        
        if query.facts and precedent.facts:
            similarity = difflib.SequenceMatcher(None, query.facts, precedent.facts).ratio()
            score += 25.0 * similarity
        
        if query.legal_issues:
            query_issues = set(query.legal_issues)
            precedent_issues = set(precedent.legal_issues or [])
            if precedent_issues:
                intersection = query_issues & precedent_issues
                union = query_issues | precedent_issues
                if union:
                    score += 15.0 * (len(intersection) / len(union))
        else:
            score += 7.5
        
        return round(score / max_score, 4)
