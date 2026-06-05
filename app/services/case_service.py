from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
import re

from app.models.case import (
    Case, CaseType, CaseStatus, CasePriority, CaseComplexity, CaseRiskLevel,
    CaseStatusHistory, RiskAlert
)
from app.models.user import Judge, User, Department
from app.schemas.case import (
    CaseFilingRequest, ComplexityAssessmentRequest, ComplexityAssessmentResult,
    AssignmentRequest, AssignmentResult, RiskAssessmentRequest, RiskAssessmentResult,
    UrgencyAssessmentRequest, UrgencyAssessmentResult, DurationPredictionRequest,
    DurationPredictionResult
)
from app.core.config import settings


CASE_TYPE_KEYWORDS = {
    CaseType.CIVIL: ["民事", "合同纠纷", "侵权", "债务", "赔偿", "违约"],
    CaseType.CRIMINAL: ["刑事", "犯罪", "公诉", "盗窃", "诈骗", "故意伤害", "贪污", "受贿"],
    CaseType.ADMINISTRATIVE: ["行政", "行政复议", "行政处罚", "行政诉讼", "政府信息公开"],
    CaseType.COMMERCIAL: ["商事", "公司", "股权", "破产", "清算", "证券", "保险"],
    CaseType.INTELLECTUAL_PROPERTY: ["知识产权", "专利", "商标", "著作权", "版权", "侵权"],
    CaseType.LABOR: ["劳动", "劳动合同", "工伤", "工资", "社保", "劳动争议"],
    CaseType.MARRIAGE_FAMILY: ["婚姻", "离婚", "继承", "抚养", "赡养", "收养", "财产分割"],
    CaseType.PROPERTY: ["物权", "房产", "土地", "租赁", "抵押", "担保", "相邻权"],
    CaseType.CONTRACT: ["合同", "买卖", "借款", "租赁", "承揽", "建设工程", "服务"],
    CaseType.TORT: ["侵权", "人身损害", "精神损害", "产品责任", "医疗损害", "交通事故"]
}


CAUSE_OF_ACTION_MAPPING = {
    "离婚纠纷": CaseType.MARRIAGE_FAMILY,
    "劳动合同纠纷": CaseType.LABOR,
    "民间借贷纠纷": CaseType.CONTRACT,
    "买卖合同纠纷": CaseType.CONTRACT,
    "交通事故责任纠纷": CaseType.TORT,
    "医疗损害责任纠纷": CaseType.TORT,
    "行政复议": CaseType.ADMINISTRATIVE,
    "盗窃罪": CaseType.CRIMINAL,
    "诈骗罪": CaseType.CRIMINAL,
    "股权转让纠纷": CaseType.COMMERCIAL,
    "专利侵权纠纷": CaseType.INTELLECTUAL_PROPERTY,
    "商标侵权纠纷": CaseType.INTELLECTUAL_PROPERTY,
    "著作权侵权纠纷": CaseType.INTELLECTUAL_PROPERTY,
    "房屋买卖合同纠纷": CaseType.PROPERTY,
    "继承纠纷": CaseType.MARRIAGE_FAMILY,
    "劳动争议": CaseType.LABOR,
    "工伤认定": CaseType.LABOR
}


DURATION_BASELINES = {
    CaseType.CIVIL: {CaseComplexity.SIMPLE: 60, CaseComplexity.STANDARD: 90, CaseComplexity.COMPLEX: 150, CaseComplexity.VERY_COMPLEX: 240},
    CaseType.CRIMINAL: {CaseComplexity.SIMPLE: 45, CaseComplexity.STANDARD: 75, CaseComplexity.COMPLEX: 120, CaseComplexity.VERY_COMPLEX: 180},
    CaseType.ADMINISTRATIVE: {CaseComplexity.SIMPLE: 45, CaseComplexity.STANDARD: 75, CaseComplexity.COMPLEX: 120, CaseComplexity.VERY_COMPLEX: 180},
    CaseType.COMMERCIAL: {CaseComplexity.SIMPLE: 75, CaseComplexity.STANDARD: 120, CaseComplexity.COMPLEX: 180, CaseComplexity.VERY_COMPLEX: 300},
    CaseType.INTELLECTUAL_PROPERTY: {CaseComplexity.SIMPLE: 90, CaseComplexity.STANDARD: 150, CaseComplexity.COMPLEX: 240, CaseComplexity.VERY_COMPLEX: 365},
    CaseType.LABOR: {CaseComplexity.SIMPLE: 45, CaseComplexity.STANDARD: 60, CaseComplexity.COMPLEX: 90, CaseComplexity.VERY_COMPLEX: 150},
    CaseType.MARRIAGE_FAMILY: {CaseComplexity.SIMPLE: 45, CaseComplexity.STANDARD: 75, CaseComplexity.COMPLEX: 120, CaseComplexity.VERY_COMPLEX: 180},
    CaseType.PROPERTY: {CaseComplexity.SIMPLE: 60, CaseComplexity.STANDARD: 90, CaseComplexity.COMPLEX: 150, CaseComplexity.VERY_COMPLEX: 240},
    CaseType.CONTRACT: {CaseComplexity.SIMPLE: 60, CaseComplexity.STANDARD: 90, CaseComplexity.COMPLEX: 150, CaseComplexity.VERY_COMPLEX: 240},
    CaseType.TORT: {CaseComplexity.SIMPLE: 60, CaseComplexity.STANDARD: 90, CaseComplexity.COMPLEX: 150, CaseComplexity.VERY_COMPLEX: 240},
    CaseType.OTHER: {CaseComplexity.SIMPLE: 60, CaseComplexity.STANDARD: 90, CaseComplexity.COMPLEX: 150, CaseComplexity.VERY_COMPLEX: 240}
}


class CaseService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def identify_case_type(self, title: str, description: str, cause_of_action: str, keywords: Optional[List[str]] = None) -> CaseType:
        if cause_of_action and cause_of_action in CAUSE_OF_ACTION_MAPPING:
            return CAUSE_OF_ACTION_MAPPING[cause_of_action]

        all_text = f"{title} {description} {' '.join(keywords or [])} {cause_of_action}"
        scores: Dict[CaseType, int] = {}

        for case_type, keyword_list in CASE_TYPE_KEYWORDS.items():
            score = 0
            for keyword in keyword_list:
                if re.search(re.escape(keyword), all_text, re.IGNORECASE):
                    score += 1
            if score > 0:
                scores[case_type] = score

        if scores:
            return max(scores.items(), key=lambda x: x[1])[0]

        return CaseType.OTHER

    async def assess_complexity(self, request: ComplexityAssessmentRequest) -> ComplexityAssessmentResult:
        factors: Dict[str, float] = {}
        total_score = 0.0
        suggestions: List[str] = []

        if request.involved_amount >= 100000000:
            factors["amount"] = 25.0
            suggestions.append("涉案金额特别巨大，建议组成合议庭审理")
        elif request.involved_amount >= 10000000:
            factors["amount"] = 18.0
            suggestions.append("涉案金额巨大，需重点关注财产保全")
        elif request.involved_amount >= 1000000:
            factors["amount"] = 12.0
        elif request.involved_amount >= 100000:
            factors["amount"] = 6.0
        else:
            factors["amount"] = 2.0
        total_score += factors["amount"]

        if request.party_count >= 10:
            factors["parties"] = 20.0
            suggestions.append("当事人众多，建议提前做好送达安排")
        elif request.party_count >= 5:
            factors["parties"] = 14.0
        elif request.party_count >= 3:
            factors["parties"] = 8.0
        else:
            factors["parties"] = 3.0
        total_score += factors["parties"]

        if request.evidence_count >= 50:
            factors["evidence"] = 20.0
            suggestions.append("证据材料较多，建议组织证据交换")
        elif request.evidence_count >= 20:
            factors["evidence"] = 14.0
        elif request.evidence_count >= 10:
            factors["evidence"] = 8.0
        else:
            factors["evidence"] = 3.0
        total_score += factors["evidence"]

        legal_complexity_map = {
            "simple": 5.0,
            "standard": 10.0,
            "complex": 20.0,
            "very_complex": 30.0
        }
        factors["legal_relation"] = legal_complexity_map.get(request.legal_relation_complexity, 10.0)
        if factors["legal_relation"] >= 20.0:
            suggestions.append("法律关系复杂，建议安排资深法官审理")
        total_score += factors["legal_relation"]

        if request.has_foreign_element:
            factors["foreign_element"] = 15.0
            suggestions.append("案件涉及涉外因素，需注意涉外程序")
            total_score += factors["foreign_element"]

        if request.has_expert_evaluation:
            factors["expert_evaluation"] = 10.0
            suggestions.append("案件需要司法鉴定/评估，需预留相应时间")
            total_score += factors["expert_evaluation"]

        if request.has_multiple_claims:
            factors["multiple_claims"] = 8.0
            total_score += factors["multiple_claims"]

        if total_score >= 80:
            complexity_level = CaseComplexity.VERY_COMPLEX
        elif total_score >= 55:
            complexity_level = CaseComplexity.COMPLEX
        elif total_score >= 30:
            complexity_level = CaseComplexity.STANDARD
        else:
            complexity_level = CaseComplexity.SIMPLE

        return ComplexityAssessmentResult(
            complexity_score=round(total_score, 2),
            complexity_level=complexity_level,
            factors=factors,
            suggestions=suggestions
        )

    async def assess_urgency(self, request: UrgencyAssessmentRequest) -> UrgencyAssessmentResult:
        factors: Dict[str, float] = {}
        total_score = 0.0
        suggestions: List[str] = []

        if request.time_sensitive:
            factors["time_sensitive"] = 30.0
            suggestions.append("案件时间敏感，建议优先处理")
            total_score += factors["time_sensitive"]

        if request.has_preservation_application:
            factors["preservation"] = 25.0
            suggestions.append("有保全申请，需在48小时内作出裁定")
            total_score += factors["preservation"]

        if request.has_public_opinion_risk:
            factors["public_opinion"] = 25.0
            suggestions.append("存在舆情风险，建议加强舆情监控")
            total_score += factors["public_opinion"]

        if request.deadline_within_days is not None:
            if request.deadline_within_days <= 7:
                factors["deadline"] = 30.0
                suggestions.append("办理期限紧张，需立即启动程序")
            elif request.deadline_within_days <= 15:
                factors["deadline"] = 20.0
            elif request.deadline_within_days <= 30:
                factors["deadline"] = 10.0
            else:
                factors["deadline"] = 5.0
            total_score += factors["deadline"]

        if request.involves_emergency:
            factors["emergency"] = 35.0
            suggestions.append("涉及紧急情况，建议启动应急处理程序")
            total_score += factors["emergency"]

        if total_score >= 85:
            priority = CasePriority.EMERGENCY
        elif total_score >= 70:
            priority = CasePriority.URGENT
        elif total_score >= 40:
            priority = CasePriority.HIGH
        elif total_score >= 20:
            priority = CasePriority.NORMAL
        else:
            priority = CasePriority.LOW

        return UrgencyAssessmentResult(
            urgency_score=round(total_score, 2),
            priority=priority,
            factors=factors,
            suggestions=suggestions
        )

    async def assess_risk(self, request: RiskAssessmentRequest) -> RiskAssessmentResult:
        risk_factors: List[str] = []
        sensitivity_flags: Dict[str, bool] = {
            "government_party": request.has_government_party,
            "state_owned_enterprise": request.has_state_owned_enterprise,
            "group_litigation": request.is_group_litigation,
            "public_opinion": request.has_public_opinion_risk,
            "criminal_element": request.has_criminal_element,
            "foreign_element": request.has_foreign_element,
            "national_security": request.involves_national_security
        }
        total_score = 0.0
        suggestions: List[str] = []

        if request.has_government_party:
            total_score += 20.0
            risk_factors.append("涉及政府部门")
            suggestions.append("涉及政府部门，需妥善处理官民关系")

        if request.has_state_owned_enterprise:
            total_score += 15.0
            risk_factors.append("涉及国有企业")
            suggestions.append("涉及国有企业，注意国有资产保护")

        if request.is_group_litigation:
            if request.group_size >= 50:
                total_score += 35.0
                risk_factors.append("50人以上群体性诉讼")
                suggestions.append("重大群体性案件，建议启动重大案件报告制度")
            elif request.group_size >= 10:
                total_score += 25.0
                risk_factors.append("10人以上群体性诉讼")
                suggestions.append("群体性案件，需做好维稳工作")
            else:
                total_score += 15.0
                risk_factors.append("群体性诉讼")

        if request.has_public_opinion_risk:
            total_score += 25.0
            risk_factors.append("存在舆情风险")
            suggestions.append("存在舆情风险，建议宣传部门提前介入")

        if request.involved_amount >= 50000000:
            total_score += 15.0
            risk_factors.append("涉案金额5000万以上")

        if request.has_criminal_element:
            total_score += 20.0
            risk_factors.append("涉及刑事因素")

        if request.has_foreign_element:
            total_score += 15.0
            risk_factors.append("涉及涉外因素")

        if request.involves_national_security:
            total_score += 40.0
            risk_factors.append("涉及国家安全")
            suggestions.append("涉及国家安全案件，需严格按照保密规定处理")

        if request.case_type in [CaseType.CRIMINAL, CaseType.COMMERCIAL, CaseType.INTELLECTUAL_PROPERTY]:
            total_score += 5.0

        if total_score >= 80:
            risk_level = CaseRiskLevel.SENSITIVE
            need_leader_review = True
            suggestions.append("高风险敏感案件，必须由院领导指定承办法官")
        elif total_score >= 60:
            risk_level = CaseRiskLevel.HIGH_RISK
            need_leader_review = True
            suggestions.append("高风险案件，需院领导审核")
        elif total_score >= 40:
            risk_level = CaseRiskLevel.ATTENTION
            need_leader_review = False
            suggestions.append("需关注案件，建议安排经验丰富的法官")
        else:
            risk_level = CaseRiskLevel.NORMAL
            need_leader_review = False

        return RiskAssessmentResult(
            risk_score=round(total_score, 2),
            risk_level=risk_level,
            risk_factors=risk_factors,
            sensitivity_flags=sensitivity_flags,
            need_leader_review=need_leader_review,
            suggestions=suggestions
        )

    async def get_available_judges(self, case_type: CaseType) -> List[Judge]:
        stmt = (
            select(Judge)
            .where(
                and_(
                    Judge.is_active == True,
                    or_(
                        func.array_to_string(Judge.case_types, ',').like(f"%{case_type.value}%"),
                        func.array_length(Judge.case_types, 1) == None
                    )
                )
            )
            .order_by(Judge.current_load.asc())
        )
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def calculate_judge_match_score(self, judge: Judge, request: AssignmentRequest) -> Tuple[float, str]:
        score = 0.0
        reasons = []

        if judge.case_types and request.case_type.value in judge.case_types:
            score += 35.0
            reasons.append("案件类型专长匹配")
        elif judge.specialties:
            specialty_match = any(
                request.case_type.value.lower() in s.lower() for s in judge.specialties
            )
            if specialty_match:
                score += 25.0
                reasons.append("专业领域匹配")

        load_ratio = judge.current_load / max(judge.max_load, 1)
        if load_ratio < 0.3:
            score += 25.0
            reasons.append("当前负荷较低")
        elif load_ratio < 0.5:
            score += 20.0
            reasons.append("当前负荷适中")
        elif load_ratio < 0.7:
            score += 10.0
            reasons.append("当前负荷较高")
        else:
            score += 0.0
            reasons.append("当前负荷接近饱和")

        if request.complexity in [CaseComplexity.COMPLEX, CaseComplexity.VERY_COMPLEX]:
            if judge.historical_case_count >= 200:
                score += 20.0
                reasons.append("资深法官，适合复杂案件")
            elif judge.historical_case_count >= 100:
                score += 15.0
                reasons.append("经验较丰富")
            else:
                score += 5.0
                reasons.append("经验相对较少")
        else:
            score += 10.0
            reasons.append("案件难度适中")

        if request.priority in [CasePriority.URGENT, CasePriority.EMERGENCY]:
            if judge.average_closure_days < 60:
                score += 15.0
                reasons.append("结案速度快，适合紧急案件")
            elif judge.average_closure_days < 90:
                score += 10.0
                reasons.append("结案速度较快")
            else:
                score += 5.0
        else:
            score += 10.0

        score += (1.0 / max(judge.allocation_weight, 0.1)) * 10.0

        performance_bonus = min(judge.performance_score / 10.0, 10.0)
        score += performance_bonus
        if performance_bonus >= 8.0:
            reasons.append("绩效表现优秀")

        return round(score, 2), "；".join(reasons)

    async def assign_judge(self, request: AssignmentRequest, assigned_by: int) -> AssignmentResult:
        if request.preferred_judge_id and not request.force_assignment:
            stmt = select(Judge).where(Judge.id == request.preferred_judge_id, Judge.is_active == True)
            result = await self.db.execute(stmt)
            preferred_judge = result.scalar_one_or_none()
            if preferred_judge:
                if preferred_judge.current_load >= preferred_judge.max_load:
                    if not request.force_assignment:
                        raise ValueError(f"指定法官当前案件已满（{preferred_judge.current_load}/{preferred_judge.max_load}）")
                match_score, reason = await self.calculate_judge_match_score(preferred_judge, request)
                return AssignmentResult(
                    judge_id=preferred_judge.id,
                    judge_name="",
                    department="",
                    position="",
                    match_score=match_score,
                    current_load=preferred_judge.current_load,
                    max_load=preferred_judge.max_load,
                    allocation_weight=preferred_judge.allocation_weight,
                    historical_case_count=preferred_judge.historical_case_count,
                    average_closure_days=preferred_judge.average_closure_days,
                    reason=f"指定法官：{reason}"
                )

        available_judges = await self.get_available_judges(request.case_type)
        
        if not available_judges:
            stmt = select(Judge).where(Judge.is_active == True).order_by(Judge.current_load.asc())
            result = await self.db.execute(stmt)
            available_judges = result.scalars().all()
            if not available_judges:
                raise ValueError("没有可用的法官")

        judge_scores = []
        for judge in available_judges:
            if judge.current_load >= judge.max_load and not request.force_assignment:
                continue
            score, reason = await self.calculate_judge_match_score(judge, request)
            judge_scores.append((judge, score, reason))

        if not judge_scores:
            raise ValueError("所有法官均已满负荷，请启用强制分配")

        judge_scores.sort(key=lambda x: x[1], reverse=True)
        best_judge, best_score, best_reason = judge_scores[0]

        department = await self.db.get(Department, best_judge.department_id)
        user = await self.db.get(User, best_judge.user_id)

        return AssignmentResult(
            judge_id=best_judge.id,
            judge_name=user.full_name if user else "",
            department=department.name if department else "",
            position=best_judge.position or "",
            match_score=best_score,
            current_load=best_judge.current_load,
            max_load=best_judge.max_load,
            allocation_weight=best_judge.allocation_weight,
            historical_case_count=best_judge.historical_case_count,
            average_closure_days=best_judge.average_closure_days,
            reason=best_reason
        )

    async def predict_duration(self, request: DurationPredictionRequest) -> DurationPredictionResult:
        base_days = DURATION_BASELINES.get(request.case_type, {}).get(request.complexity, 90)
        factors: List[str] = []
        breakdown: Dict[str, int] = {"立案审查": 7, "送达": 10, "答辩举证": 15, "开庭审理": 15, "评议裁决": 10, "其他": 0}

        if request.judge_id:
            judge = await self.db.get(Judge, request.judge_id)
            if judge:
                judge_factor = judge.average_closure_days / 90.0
                base_days = int(base_days * judge_factor)
                factors.append(f"法官历史平均结案周期：{judge.average_closure_days}天")
                breakdown["其他"] += max(0, int(judge.average_closure_days - 60))

        evidence_factor = 1.0
        if request.evidence_count >= 50:
            evidence_factor = 1.3
            factors.append("证据数量多（≥50份），预计增加30%时间")
            breakdown["答辩举证"] += 15
        elif request.evidence_count >= 20:
            evidence_factor = 1.15
            factors.append("证据数量较多（≥20份），预计增加15%时间")
            breakdown["答辩举证"] += 7
        base_days = int(base_days * evidence_factor)

        party_factor = 1.0
        if request.party_count >= 10:
            party_factor = 1.25
            factors.append("当事人众多（≥10人），预计增加25%时间")
            breakdown["送达"] += 10
        elif request.party_count >= 5:
            party_factor = 1.1
            factors.append("当事人较多（≥5人），预计增加10%时间")
            breakdown["送达"] += 5
        base_days = int(base_days * party_factor)

        if request.involved_amount >= 100000000:
            factors.append("涉案金额特别巨大，需更审慎处理")
            base_days += 30
        elif request.involved_amount >= 10000000:
            factors.append("涉案金额巨大")
            base_days += 15

        complexity_adjustment = {
            CaseComplexity.SIMPLE: -10,
            CaseComplexity.STANDARD: 0,
            CaseComplexity.COMPLEX: 20,
            CaseComplexity.VERY_COMPLEX: 40
        }
        base_days += complexity_adjustment.get(request.complexity, 0)
        factors.append(f"案件复杂度：{request.complexity.value}")

        estimated_days = max(30, base_days)
        min_days = max(20, int(estimated_days * 0.7))
        max_days = int(estimated_days * 1.4)

        confidence = 0.85
        if request.complexity in [CaseComplexity.COMPLEX, CaseComplexity.VERY_COMPLEX]:
            confidence = 0.7

        return DurationPredictionResult(
            estimated_days=estimated_days,
            min_days=min_days,
            max_days=max_days,
            confidence=confidence,
            breakdown=breakdown,
            factors=factors
        )

    async def generate_case_number(self) -> str:
        current_year = datetime.now().year
        stmt = (
            select(func.count(Case.id))
            .where(func.extract('year', Case.filing_date) == current_year)
        )
        result = await self.db.execute(stmt)
        count = result.scalar() or 0
        sequence = count + 1
        return f"({current_year})民初字第{sequence:06d}号"

    async def create_risk_alert(self, case_id: int, risk_result: RiskAssessmentResult, created_by: int):
        if risk_result.risk_level in [CaseRiskLevel.HIGH_RISK, CaseRiskLevel.SENSITIVE]:
            alert = RiskAlert(
                alert_type="risk_assessment",
                alert_level=risk_result.risk_level.value,
                case_id=case_id,
                title=f"案件风险预警：{risk_result.risk_level.value}",
                message="该案件评估为" + risk_result.risk_level.value + "，涉及风险因素：" + "、".join(risk_result.risk_factors),
                data={"risk_factors": risk_result.risk_factors, "sensitivity_flags": risk_result.sensitivity_flags},
                threshold_value=settings.HIGH_RISK_SCORE,
                actual_value=risk_result.risk_score,
                suggestions=risk_result.suggestions,
            )
            self.db.add(alert)

    async def create_status_history(self, case_id: int, old_status: Optional[CaseStatus], new_status: CaseStatus, changed_by: int, remarks: Optional[str] = None):
        history = CaseStatusHistory(
            case_id=case_id,
            old_status=old_status,
            new_status=new_status,
            changed_by=changed_by,
            remarks=remarks
        )
        self.db.add(history)

    async def process_filing(self, request: CaseFilingRequest, created_by: int) -> Case:
        case_type = request.case_type
        if not case_type:
            case_type = await self.identify_case_type(
                title=request.title,
                description=request.description,
                cause_of_action=request.cause_of_action,
                keywords=request.keywords
            )

        party_count = len(request.plaintiff) + len(request.defendant) + len(request.third_parties or [])
        legal_relation_complexity = "complex" if party_count > 5 or request.evidence_count > 20 else "standard"

        complexity_result = await self.assess_complexity(ComplexityAssessmentRequest(
            case_type=case_type,
            involved_amount=request.involved_amount,
            party_count=party_count,
            evidence_count=request.evidence_count,
            legal_relation_complexity=legal_relation_complexity,
            has_multiple_claims=len(request.legal_claims) > 1
        ))

        urgency_result = await self.assess_urgency(UrgencyAssessmentRequest(
            time_sensitive=request.time_sensitive,
            has_preservation_application=request.has_preservation_application,
            has_public_opinion_risk=request.has_public_opinion_risk
        ))

        risk_result = await self.assess_risk(RiskAssessmentRequest(
            has_government_party=request.has_government_party,
            has_state_owned_enterprise=request.has_state_owned_enterprise,
            is_group_litigation=request.is_group_litigation,
            group_size=party_count if request.is_group_litigation else 0,
            has_public_opinion_risk=request.has_public_opinion_risk,
            involved_amount=request.involved_amount,
            case_type=case_type
        ))

        duration_result = await self.predict_duration(DurationPredictionRequest(
            case_type=case_type,
            complexity=complexity_result.complexity_level,
            involved_amount=request.involved_amount,
            evidence_count=request.evidence_count,
            party_count=party_count
        ))

        case_number = request.case_number or await self.generate_case_number()
        filing_date = request.filing_date or datetime.utcnow()
        deadline = filing_date + timedelta(days=duration_result.estimated_days)

        case = Case(
            case_number=case_number,
            title=request.title,
            case_type=case_type,
            status=CaseStatus.PENDING_REVIEW,
            priority=urgency_result.priority,
            complexity=complexity_result.complexity_level,
            risk_level=risk_result.risk_level,
            description=request.description,
            keywords=request.keywords or [],
            case_facts=request.case_facts,
            legal_claims=[lc.model_dump(mode='json') for lc in request.legal_claims],
            complexity_score=complexity_result.complexity_score,
            urgency_score=urgency_result.urgency_score,
            risk_score=risk_result.risk_score,
            sensitivity_flags=risk_result.sensitivity_flags,
            plaintiff=[p.model_dump(mode='json') for p in request.plaintiff],
            defendant=[d.model_dump(mode='json') for d in request.defendant],
            third_parties=[t.model_dump(mode='json') for t in (request.third_parties or [])],
            attorneys=[a.model_dump(mode='json') for a in (request.attorneys or [])],
            prosecutors=request.prosecutors or [],
            filing_date=filing_date,
            estimated_days=request.estimated_days or duration_result.estimated_days,
            deadline=deadline,
            created_by=created_by,
            need_leader_review=risk_result.need_leader_review,
            extra_data={
                "cause_of_action": request.cause_of_action,
                "involved_amount": request.involved_amount,
                "evidence_count": request.evidence_count,
                "has_preservation_application": request.has_preservation_application,
                "time_sensitive": request.time_sensitive,
                "social_impact": request.social_impact,
                "complexity_factors": complexity_result.factors,
                "urgency_factors": urgency_result.factors,
                "risk_factors": risk_result.risk_factors,
                "duration_prediction": duration_result.model_dump(mode='json'),
                "complexity_suggestions": complexity_result.suggestions,
                "urgency_suggestions": urgency_result.suggestions,
                "risk_suggestions": risk_result.suggestions
            }
        )

        self.db.add(case)
        await self.db.flush()

        await self.create_status_history(
            case_id=case.id,
            old_status=None,
            new_status=CaseStatus.PENDING_REVIEW,
            changed_by=created_by,
            remarks="案件提交立案"
        )

        await self.create_risk_alert(case.id, risk_result, created_by)

        if risk_result.need_leader_review:
            case.need_leader_review = True
            alert = RiskAlert(
                alert_type="leader_review_required",
                alert_level="high",
                case_id=case.id,
                title="需要院领导审核",
                message=f"该案件为{risk_result.risk_level.value}，需要院领导指定承办法官",
                data={"risk_level": risk_result.risk_level.value, "risk_factors": risk_result.risk_factors},
                suggestions=["请院领导尽快指定承办法官"],
            )
            self.db.add(alert)

        return case

    async def get_case_list(
        self,
        skip: int = 0,
        limit: int = 50,
        status: Optional[CaseStatus] = None,
        case_type: Optional[CaseType] = None,
        risk_level: Optional[CaseRiskLevel] = None,
        judge_id: Optional[int] = None,
        created_by: Optional[int] = None,
        keyword: Optional[str] = None
    ) -> Tuple[int, List[Case]]:
        stmt = select(Case)
        conditions = []

        if status:
            conditions.append(Case.status == status)
        if case_type:
            conditions.append(Case.case_type == case_type)
        if risk_level:
            conditions.append(Case.risk_level == risk_level)
        if judge_id:
            conditions.append(Case.judge_id == judge_id)
        if created_by:
            conditions.append(Case.created_by == created_by)
        if keyword:
            conditions.append(
                or_(
                    Case.title.ilike(f"%{keyword}%"),
                    Case.case_number.ilike(f"%{keyword}%"),
                    Case.description.ilike(f"%{keyword}%")
                )
            )

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(Case.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def get_case_detail(self, case_id: int) -> Optional[Case]:
        return await self.db.get(Case, case_id)

    async def change_case_status(
        self,
        case_id: int,
        new_status: CaseStatus,
        changed_by: int,
        remarks: Optional[str] = None
    ) -> Optional[Case]:
        case = await self.db.get(Case, case_id)
        if not case:
            return None

        old_status = case.status
        case.status = new_status

        if new_status == CaseStatus.ACCEPTED and not case.acceptance_date:
            case.acceptance_date = datetime.utcnow()

        if new_status == CaseStatus.CLOSED:
            case.closed_date = datetime.utcnow()
            if case.filing_date:
                case.actual_days = (datetime.utcnow() - case.filing_date).days

        await self.create_status_history(case_id, old_status, new_status, changed_by, remarks)

        return case

    async def assign_case_to_judge(
        self,
        case_id: int,
        judge_id: int,
        assigned_by: int,
        assignment_result: AssignmentResult
    ) -> Optional[Case]:
        case = await self.db.get(Case, case_id)
        if not case:
            return None

        judge = await self.db.get(Judge, judge_id)
        if not judge:
            return None

        old_status = case.status
        case.judge_id = judge_id
        case.assigned_by = assigned_by
        case.assigned_at = datetime.utcnow()
        case.status = CaseStatus.ASSIGNED

        judge.current_load += 1

        await self.create_status_history(
            case_id,
            old_status,
            CaseStatus.ASSIGNED,
            assigned_by,
            remarks=f"分配法官：{assignment_result.judge_name}，分配理由：{assignment_result.reason}"
        )

        return case
