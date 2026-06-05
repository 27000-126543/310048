from datetime import datetime, date
from typing import Optional, List, Dict, Any, Tuple
import logging

from celery import Task
from sqlalchemy import select, and_, or_, func

from app.tasks.celery_app import celery_app
from app.core.database import get_sync_db
from app.models.judgment import (
    Judgment, JudgmentStatus, JudgmentQualityReview,
    LegalReference, CasePrecedent
)
from app.models.case import Case
from app.models.user import User, Judge
from app.models.notification import Notification, NotificationType, NotificationChannel

logger = logging.getLogger(__name__)


class DatabaseTask(Task):
    _db = None

    @property
    def db(self):
        if self._db is None:
            self._db = next(get_sync_db())
        return self._db

    def after_return(self, status, retval, task_id, args, kwargs, einfo):
        if self._db is not None:
            self._db.close()
            self._db = None


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.judgment_tasks.validate_laws_async")
def validate_laws_async(self, judgment_id: int):
    db = self.db
    logger.info(f"开始异步校验法规: judgment_id={judgment_id}")
    
    try:
        judgment = db.get(Judgment, judgment_id)
        if not judgment:
            return {"error": f"判决书 {judgment_id} 不存在"}
        
        cited_laws = judgment.cited_laws or []
        result = {
            "total_count": len(cited_laws),
            "valid_count": 0,
            "invalid_count": 0,
            "expired_count": 0,
            "amended_count": 0,
            "details": [],
            "expired_laws": [],
            "amended_laws": [],
            "overall_pass": True,
            "suggestions": [],
            "validated_at": datetime.utcnow().isoformat()
        }
        
        if not cited_laws:
            result["suggestions"].append("判决书未引用任何法律法规")
            judgment.laws_validation_result = result
            db.commit()
            return result
        
        for cited_law in cited_laws:
            law_data = cited_law if isinstance(cited_law, dict) else cited_law
            reference_id = law_data.get("reference_id")
            title = law_data.get("title", "")
            
            detail = {
                "reference_id": reference_id or 0,
                "title": title,
                "reference_number": law_data.get("reference_number"),
                "is_valid": True,
                "status": "valid",
                "expiry_date": None,
                "has_amendment": False,
                "latest_version": None,
                "issues": []
            }
            
            if reference_id:
                legal_ref = db.get(LegalReference, reference_id)
                if legal_ref:
                    detail["reference_id"] = legal_ref.id
                    detail["is_valid"] = legal_ref.is_valid
                    detail["status"] = legal_ref.status or "valid"
                    detail["expiry_date"] = legal_ref.expiry_date.isoformat() if legal_ref.expiry_date else None
                    
                    if legal_ref.amendments and len(legal_ref.amendments) > 0:
                        detail["has_amendment"] = True
                        latest_amendment = legal_ref.amendments[-1]
                        detail["latest_version"] = latest_amendment.get("version", str(legal_ref.version))
                    
                    if not legal_ref.is_valid:
                        result["invalid_count"] += 1
                        detail["issues"].append("该法规已失效")
                        if legal_ref.status == "expired":
                            result["expired_count"] += 1
                            detail["issues"].append("该法规已过有效期")
                        elif legal_ref.status == "repealed":
                            detail["issues"].append("该法规已被废止")
                    
                    if detail["has_amendment"]:
                        result["amended_count"] += 1
                        detail["issues"].append(f"该法规已修订，最新版本为{detail['latest_version']}")
                    
                    if legal_ref.expiry_date and legal_ref.expiry_date < date.today():
                        result["expired_count"] += 1
                        detail["issues"].append("该法规已过有效期")
                else:
                    detail["is_valid"] = False
                    detail["status"] = "not_found"
                    detail["issues"].append("未找到对应的法规记录")
                    result["invalid_count"] += 1
            else:
                detail["is_valid"] = False
                detail["status"] = "not_linked"
                detail["issues"].append("未关联法规库，请确认法规准确性")
                result["invalid_count"] += 1
            
            if detail["has_amendment"]:
                result["amended_laws"].append(detail)
            if not detail["is_valid"] or (detail["expiry_date"] and date.fromisoformat(detail["expiry_date"]) < date.today()):
                result["expired_laws"].append(detail)
            
            result["details"].append(detail)
        
        result["valid_count"] = result["total_count"] - result["invalid_count"]
        
        if result["invalid_count"] > 0:
            result["overall_pass"] = False
            result["suggestions"].append(f"发现 {result['invalid_count']} 条无效/失效法规，请及时更新")
        
        if result["expired_count"] > 0:
            result["suggestions"].append(f"发现 {result['expired_count']} 条已过期法规，请替换为现行有效法规")
        
        if result["amended_count"] > 0:
            result["suggestions"].append(f"发现 {result['amended_count']} 条已修订法规，建议使用最新版本")
        
        judgment.laws_validation_result = result
        judgment.laws_valid_count = result["valid_count"]
        judgment.laws_invalid_count = result["invalid_count"]
        judgment.laws_expired = result["expired_laws"]
        
        if result["invalid_count"] > 0 and judgment.drafted_by:
            _send_validation_notification(db, judgment, result)
        
        db.commit()
        logger.info(f"法规校验完成: judgment_id={judgment_id}, valid={result['valid_count']}, invalid={result['invalid_count']}")
        
        return result
    
    except Exception as e:
        db.rollback()
        logger.error(f"法规校验失败: judgment_id={judgment_id}, error={str(e)}")
        return {"error": str(e)}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.judgment_tasks.compare_with_similar_cases_async")
def compare_with_similar_cases_async(self, judgment_id: int, max_results: int = 10, min_similarity: float = 0.6):
    db = self.db
    logger.info(f"开始异步类案比对: judgment_id={judgment_id}")
    
    try:
        judgment = db.get(Judgment, judgment_id)
        if not judgment:
            return {"error": f"判决书 {judgment_id} 不存在"}
        
        case = db.get(Case, judgment.case_id)
        if not case:
            return {"error": f"关联案件不存在"}
        
        result = {
            "similar_cases_count": 0,
            "matched_cases_count": 0,
            "avg_similarity_score": 0.0,
            "decision_direction_consistency": 0.0,
            "sentence_consistency": 0.0,
            "damages_consistency": 0.0,
            "overall_consistency_score": 0.0,
            "comparisons": [],
            "major_deviations": [],
            "suggestions": [],
            "compared_at": datetime.utcnow().isoformat()
        }
        
        similar_cases = _find_similar_cases_sync(db, case, max_results, min_similarity)
        
        if not similar_cases:
            result["suggestions"].append("未找到相似案例，建议人工审核")
            judgment.case_consistency_result = result
            db.commit()
            return result
        
        result["similar_cases_count"] = len(similar_cases)
        result["matched_cases_count"] = len(similar_cases)
        
        judgment_disposition = judgment.disposition or {}
        judgment_amount = judgment_disposition.get("amount") if isinstance(judgment_disposition, dict) else None
        judgment_sentence = judgment_disposition.get("sentence") if isinstance(judgment_disposition, dict) else None
        judgment_result_text = judgment_disposition.get("result") if isinstance(judgment_disposition, dict) else None
        
        direction_matches = []
        sentence_consistencies = []
        damages_consistencies = []
        similarity_scores = []
        
        for precedent in similar_cases:
            similarity = _calculate_case_similarity_sync(case, precedent)
            similarity_scores.append(similarity)
            
            comparison = {
                "case_precedent_id": precedent.id,
                "case_number": precedent.case_number,
                "title": precedent.title,
                "similarity_score": similarity,
                "decision_direction_match": True,
                "decision_direction": precedent.decision_direction,
                "direction_deviation": None,
                "sentence_deviation_percent": None,
                "sentence_comparison": None,
                "damages_deviation_percent": None,
                "damages_comparison": None,
                "key_facts_match": True,
                "legal_issues_match": True,
                "notes": None
            }
            
            if precedent.decision_direction and judgment_result_text:
                direction_match = (
                    (precedent.decision_direction == "支持" and "支持" in str(judgment_result_text)) or
                    (precedent.decision_direction == "驳回" and "驳回" in str(judgment_result_text)) or
                    (precedent.decision_direction == "部分支持" and "部分" in str(judgment_result_text))
                )
                comparison["decision_direction_match"] = direction_match
                if not direction_match:
                    comparison["direction_deviation"] = f"类案判决方向：{precedent.decision_direction}，本判决：{judgment_result_text}"
                    result["major_deviations"].append(f"与案例 {precedent.case_number} 判决方向不一致")
                direction_matches.append(1.0 if direction_match else 0.0)
            
            if precedent.damages_amount is not None and judgment_amount is not None:
                if precedent.damages_amount > 0:
                    deviation = abs(judgment_amount - precedent.damages_amount) / precedent.damages_amount * 100
                    comparison["damages_deviation_percent"] = round(deviation, 2)
                    comparison["damages_comparison"] = {
                        "current_amount": judgment_amount,
                        "precedent_amount": precedent.damages_amount,
                        "deviation_percent": deviation
                    }
                    consistency = max(0, 100 - deviation) / 100
                    damages_consistencies.append(consistency)
                    if deviation > 30:
                        result["major_deviations"].append(
                            f"与案例 {precedent.case_number} 赔偿金额偏差{deviation:.1f}%，"
                            f"类案：{precedent.damages_amount}元，本判决：{judgment_amount}元"
                        )
            
            if precedent.sentence and judgment_sentence:
                current_months = _parse_sentence_to_months_sync(judgment_sentence)
                precedent_months = _parse_sentence_to_months_sync(precedent.sentence)
                
                if current_months and precedent_months and precedent_months > 0:
                    deviation = abs(current_months - precedent_months) / precedent_months * 100
                    comparison["sentence_deviation_percent"] = round(deviation, 2)
                    comparison["sentence_comparison"] = {
                        "current_sentence": judgment_sentence,
                        "precedent_sentence": precedent.sentence,
                        "current_months": current_months,
                        "precedent_months": precedent_months,
                        "deviation_percent": deviation
                    }
                    consistency = max(0, 100 - deviation) / 100
                    sentence_consistencies.append(consistency)
                    if deviation > 30:
                        result["major_deviations"].append(
                            f"与案例 {precedent.case_number} 量刑偏差{deviation:.1f}%，"
                            f"类案：{precedent.sentence}，本判决：{judgment_sentence}"
                        )
            
            result["comparisons"].append(comparison)
        
        if similarity_scores:
            result["avg_similarity_score"] = round(sum(similarity_scores) / len(similarity_scores), 4)
        if direction_matches:
            result["decision_direction_consistency"] = round(sum(direction_matches) / len(direction_matches), 4)
        if sentence_consistencies:
            result["sentence_consistency"] = round(sum(sentence_consistencies) / len(sentence_consistencies), 4)
        if damages_consistencies:
            result["damages_consistency"] = round(sum(damages_consistencies) / len(damages_consistencies), 4)
        
        scores = [result["decision_direction_consistency"], result["sentence_consistency"], result["damages_consistency"]]
        scores = [s for s in scores if s > 0]
        if scores:
            result["overall_consistency_score"] = round(sum(scores) / len(scores), 4)
        
        if result["overall_consistency_score"] < 0.7:
            result["suggestions"].append("与类案一致性较低，建议重点复核判决理由和裁量幅度")
        
        if result["major_deviations"]:
            result["suggestions"].append(f"发现 {len(result['major_deviations'])} 项重大偏差，需详细说明差异原因")
        
        judgment.case_consistency_result = result
        judgment.similar_cases = [
            {"id": c["case_precedent_id"], "case_number": c["case_number"], "title": c["title"]}
            for c in result["comparisons"]
        ]
        
        deviation_score = (1 - result["overall_consistency_score"]) * 100
        judgment.deviation_score = round(deviation_score, 2)
        
        if deviation_score > 30 or len(result["major_deviations"]) > 0:
            judgment.needs_senior_review = True
            reasons = []
            if deviation_score > 30:
                reasons.append(f"与类案整体偏差{deviation_score:.1f}%，超过30%阈值")
            if result["major_deviations"]:
                reasons.append(f"存在{len(result['major_deviations'])}项偏差问题需要复核")
            judgment.senior_review_reason = "；".join(reasons)
            
            if judgment.drafted_by:
                _send_deviation_notification(db, judgment, result)
        else:
            judgment.needs_senior_review = False
            judgment.senior_review_reason = None
        
        db.commit()
        logger.info(f"类案比对完成: judgment_id={judgment_id}, consistency={result['overall_consistency_score']}")
        
        return result
    
    except Exception as e:
        db.rollback()
        logger.error(f"类案比对失败: judgment_id={judgment_id}, error={str(e)}")
        return {"error": str(e)}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.judgment_tasks.full_quality_check_async")
def full_quality_check_async(self, judgment_id: int, checked_by: int):
    db = self.db
    logger.info(f"开始异步质量检查: judgment_id={judgment_id}, checked_by={checked_by}")
    
    try:
        law_result = validate_laws_async.apply(args=[judgment_id]).get()
        if "error" in law_result:
            return {"error": f"法规校验失败: {law_result['error']}"}
        
        case_result = compare_with_similar_cases_async.apply(args=[judgment_id]).get()
        if "error" in case_result:
            return {"error": f"类案比对失败: {case_result['error']}"}
        
        judgment = db.get(Judgment, judgment_id)
        if not judgment:
            return {"error": f"判决书 {judgment_id} 不存在"}
        
        format_score, format_issues = _check_format_sync(judgment)
        law_score, law_issues = _check_law_accuracy_sync(judgment, law_result)
        logic_score, logic_issues = _check_logic_sync(judgment)
        reasoning_score, reasoning_issues = _check_reasoning_sync(judgment)
        
        overall_score = round((format_score + law_score + logic_score + reasoning_score) / 4, 2)
        is_approved = overall_score >= 80 and not (format_issues + law_issues + logic_issues + reasoning_issues)
        
        all_issues = format_issues + law_issues + logic_issues + reasoning_issues
        suggestions = []
        
        if overall_score < 60:
            suggestions.append("综合评分低于60分，需全面修改")
        elif overall_score < 80:
            suggestions.append("综合评分在60-80分之间，建议针对问题进行修改")
        
        for issue in all_issues:
            if issue.get("severity") == "critical":
                suggestions.append(f"存在严重问题：{issue['description']}，必须修改")
        
        quality_result = {
            "scores": {
                "format_score": format_score,
                "law_accuracy_score": law_score,
                "logic_score": logic_score,
                "reasoning_score": reasoning_score,
                "overall_score": overall_score
            },
            "issues": all_issues,
            "format_issues": format_issues,
            "law_accuracy_issues": law_issues,
            "logic_issues": logic_issues,
            "reasoning_issues": reasoning_issues,
            "suggestions": suggestions,
            "is_approved": is_approved,
            "checked_at": datetime.utcnow().isoformat()
        }
        
        judgment.quality_check_result = quality_result
        judgment.quality_issues = all_issues
        judgment.quality_checked_by = checked_by
        judgment.quality_checked_at = datetime.utcnow()
        judgment.status = JudgmentStatus.QUALITY_CHECK.value
        
        review = JudgmentQualityReview(
            judgment_id=judgment_id,
            reviewer_id=checked_by,
            review_type="quality_check",
            format_score=format_score,
            law_accuracy_score=law_score,
            logic_score=logic_score,
            reasoning_score=reasoning_score,
            overall_score=overall_score,
            issues_found=all_issues,
            suggestions="；".join(suggestions),
            is_approved=is_approved
        )
        db.add(review)
        
        if judgment.drafted_by:
            _send_quality_notification(db, judgment, quality_result)
        
        db.commit()
        logger.info(f"质量检查完成: judgment_id={judgment_id}, score={overall_score}")
        
        return {
            "judgment_id": judgment_id,
            "overall_score": overall_score,
            "is_approved": is_approved,
            "issues_count": len(all_issues),
            "needs_senior_review": judgment.needs_senior_review
        }
    
    except Exception as e:
        db.rollback()
        logger.error(f"质量检查失败: judgment_id={judgment_id}, error={str(e)}")
        return {"error": str(e)}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.judgment_tasks.update_legal_reference_validity")
def update_legal_reference_validity(self):
    db = self.db
    logger.info("开始更新法规有效性状态")
    
    try:
        today = date.today()
        stmt = select(LegalReference).where(
            and_(
                LegalReference.expiry_date != None,
                LegalReference.expiry_date < today,
                LegalReference.is_valid == True
            )
        )
        result = db.execute(stmt)
        expired_refs = result.scalars().all()
        
        for ref in expired_refs:
            ref.is_valid = False
            ref.status = "expired"
            logger.info(f"标记法规为已过期: reference_id={ref.id}, title={ref.title}")
        
        db.commit()
        logger.info(f"法规有效性更新完成: 共更新{len(expired_refs)}条")
        
        return {
            "updated_count": len(expired_refs)
        }
    
    except Exception as e:
        db.rollback()
        logger.error(f"法规有效性更新失败: error={str(e)}")
        return {"error": str(e)}


def _find_similar_cases_sync(db, case: Case, max_results: int, min_similarity: float) -> List[CasePrecedent]:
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
    result = db.execute(stmt)
    candidates = result.scalars().all()
    
    scored_cases = []
    for precedent in candidates:
        score = _calculate_case_similarity_sync(case, precedent)
        if score >= min_similarity:
            scored_cases.append((score, precedent))
    
    scored_cases.sort(key=lambda x: x[0], reverse=True)
    return [case for _, case in scored_cases[:max_results]]


def _calculate_case_similarity_sync(case: Case, precedent: CasePrecedent) -> float:
    import difflib
    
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
    
    score += 20.0
    
    return round(score / max_score, 4)


def _parse_sentence_to_months_sync(sentence: str) -> Optional[int]:
    import re
    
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


def _check_format_sync(judgment: Judgment) -> Tuple[float, List[Dict[str, Any]]]:
    score = 100.0
    issues = []
    
    if not judgment.judgment_number:
        score -= 15
        issues.append({
            "category": "format",
            "severity": "major",
            "description": "缺少判决书编号",
            "location": "header",
            "suggestion": "请补充判决书编号"
        })
    
    if not judgment.title:
        score -= 10
        issues.append({
            "category": "format",
            "severity": "major",
            "description": "缺少判决书标题",
            "location": "header",
            "suggestion": "请补充判决书标题"
        })
    
    if not judgment.facts_found:
        score -= 15
        issues.append({
            "category": "format",
            "severity": "major",
            "description": "缺少查明事实部分",
            "location": "facts_found",
            "suggestion": "请补充查明事实部分"
        })
    
    if not judgment.reasons:
        score -= 20
        issues.append({
            "category": "format",
            "severity": "critical",
            "description": "缺少判决理由部分",
            "location": "reasons",
            "suggestion": "必须补充判决理由部分"
        })
    
    if not judgment.decision:
        score -= 20
        issues.append({
            "category": "format",
            "severity": "critical",
            "description": "缺少判决主文部分",
            "location": "decision",
            "suggestion": "必须补充判决主文部分"
        })
    
    return max(0, round(score, 2)), issues


def _check_law_accuracy_sync(judgment: Judgment, law_result: Dict[str, Any]) -> Tuple[float, List[Dict[str, Any]]]:
    score = 100.0
    issues = []
    
    invalid_count = law_result.get("invalid_count", 0)
    expired_count = law_result.get("expired_count", 0)
    amended_count = law_result.get("amended_count", 0)
    total_count = law_result.get("total_count", 0)
    
    if total_count > 0:
        score -= invalid_count * 20
        score -= expired_count * 15
        score -= amended_count * 5
    
    for law in law_result.get("expired_laws", []):
        law_title = law.get("title", "未知法规")
        issues.append({
            "category": "law_accuracy",
            "severity": "critical",
            "description": f"引用了已失效的法规：{law_title}",
            "location": "cited_laws",
            "suggestion": "请替换为现行有效法规"
        })
    
    for law in law_result.get("amended_laws", []):
        law_title = law.get("title", "未知法规")
        issues.append({
            "category": "law_accuracy",
            "severity": "minor",
            "description": f"引用的法规已修订：{law_title}",
            "location": "cited_laws",
            "suggestion": "建议使用最新版本法规"
        })
    
    return max(0, round(score, 2)), issues


def _check_logic_sync(judgment: Judgment) -> Tuple[float, List[Dict[str, Any]]]:
    score = 100.0
    issues = []
    
    if judgment.facts_found and judgment.reasons:
        facts_len = len(judgment.facts_found)
        reasons_len = len(judgment.reasons)
        
        if facts_len > 0 and reasons_len < facts_len * 0.3:
            score -= 20
            issues.append({
                "category": "logic",
                "severity": "major",
                "description": "判决理由过于简略，与事实部分比例失衡",
                "location": "reasons",
                "suggestion": "建议充实判决理由，详细说明事实认定和法律适用的逻辑关系"
            })
    
    if judgment.reasons and judgment.decision:
        if "本院认为" not in judgment.reasons and "综上所述" not in judgment.reasons:
            score -= 10
            issues.append({
                "category": "logic",
                "severity": "minor",
                "description": "判决理由部分缺少规范的论述结构",
                "location": "reasons",
                "suggestion": "建议使用'本院认为'、'综上所述'等规范表述"
            })
    
    return max(0, round(score, 2)), issues


def _check_reasoning_sync(judgment: Judgment) -> Tuple[float, List[Dict[str, Any]]]:
    score = 100.0
    issues = []
    
    if not judgment.reasons or len(judgment.reasons) < 100:
        score -= 30
        issues.append({
            "category": "reasoning",
            "severity": "critical",
            "description": "判决理由过于简单，未能充分说理",
            "location": "reasons",
            "suggestion": "应当围绕争议焦点，从事实认定、证据采信、法律适用等方面充分说理"
        })
    elif len(judgment.reasons) < 300:
        score -= 15
        issues.append({
            "category": "reasoning",
            "severity": "major",
            "description": "判决理由不够充分",
            "location": "reasons",
            "suggestion": "建议进一步充实说理内容"
        })
    
    if judgment.reasons:
        vague_expressions = ["根据相关规定", "依据有关法律", "酌情"]
        for expr in vague_expressions:
            if expr in judgment.reasons:
                score -= 5
                issues.append({
                    "category": "reasoning",
                    "severity": "minor",
                    "description": f"使用了模糊表述：'{expr}'",
                    "location": "reasons",
                    "suggestion": "建议明确具体法律条款或事实依据"
                })
    
    return max(0, round(score, 2)), issues


def _send_validation_notification(db, judgment: Judgment, result: Dict[str, Any]):
    try:
        title = "【法规校验提醒】判决书引用法规存在问题"
        content = (
            f"判决书《{judgment.title}》的法规校验已完成。\n"
            f"共校验 {result['total_count']} 条法规，其中：\n"
            f"  - 有效：{result['valid_count']} 条\n"
            f"  - 无效/失效：{result['invalid_count']} 条\n"
            f"  - 已过期：{result['expired_count']} 条\n"
            f"  - 已修订：{result['amended_count']} 条\n\n"
        )
        if result["suggestions"]:
            content += "建议：\n" + "\n".join(result["suggestions"])
        
        notification = Notification(
            user_id=judgment.drafted_by,
            notification_type=NotificationType.SYSTEM,
            title=title,
            message=content,
            channels=[NotificationChannel.IN_APP],
            priority="high",
            scheduled_at=datetime.utcnow()
        )
        db.add(notification)
    except Exception as e:
        logger.error(f"发送法规校验通知失败: {str(e)}")


def _send_deviation_notification(db, judgment: Judgment, result: Dict[str, Any]):
    try:
        title = "【类案比对提醒】判决与类案存在偏差，需资深法官复审"
        content = (
            f"判决书《{judgment.title}》的类案比对已完成。\n"
            f"整体一致性评分：{result['overall_consistency_score'] * 100:.1f}%\n"
            f"发现 {len(result['major_deviations'])} 项重大偏差：\n"
        )
        for i, dev in enumerate(result["major_deviations"][:5], 1):
            content += f"  {i}. {dev}\n"
        
        if len(result["major_deviations"]) > 5:
            content += f"  ... 还有 {len(result['major_deviations']) - 5} 项偏差\n"
        
        content += "\n该判决已自动触发资深法官复审机制。"
        
        if judgment.drafted_by:
            notification = Notification(
                user_id=judgment.drafted_by,
                notification_type=NotificationType.SYSTEM,
                title=title,
                message=content,
                channels=[NotificationChannel.IN_APP],
                priority="high",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)
        
        senior_judges_stmt = select(Judge).where(
            and_(
                Judge.is_active == True,
                Judge.position.ilike("%庭长%")
            )
        )
        senior_result = db.execute(senior_judges_stmt)
        senior_judges = senior_result.scalars().all()
        
        for judge in senior_judges:
            if judge.user_id:
                senior_notification = Notification(
                    user_id=judge.user_id,
                    notification_type=NotificationType.SYSTEM,
                    title="【复审待办】有判决书需要您的复审",
                    message=content,
                    channels=[NotificationChannel.IN_APP],
                    priority="urgent",
                    scheduled_at=datetime.utcnow()
                )
                db.add(senior_notification)
    
    except Exception as e:
        logger.error(f"发送类案比对通知失败: {str(e)}")


def _send_quality_notification(db, judgment: Judgment, result: Dict[str, Any]):
    try:
        scores = result["scores"]
        title = "【质量检查提醒】判决书质量检查已完成"
        content = (
            f"判决书《{judgment.title}》的质量检查已完成。\n"
            f"综合评分：{scores['overall_score']} 分\n"
            f"  - 格式：{scores['format_score']} 分\n"
            f"  - 法律准确性：{scores['law_accuracy_score']} 分\n"
            f"  - 逻辑性：{scores['logic_score']} 分\n"
            f"  - 说理性：{scores['reasoning_score']} 分\n"
            f"发现问题：{len(result['issues'])} 个\n"
            f"是否通过：{'是' if result['is_approved'] else '否'}\n\n"
        )
        if result["suggestions"]:
            content += "建议：\n" + "\n".join(result["suggestions"])
        
        if judgment.needs_senior_review:
            content += "\n⚠️ 该判决需要资深法官复审"
        
        notification = Notification(
            user_id=judgment.drafted_by,
            notification_type=NotificationType.SYSTEM,
            title=title,
            message=content,
            channels=[NotificationChannel.IN_APP],
            priority="high",
            scheduled_at=datetime.utcnow()
        )
        db.add(notification)
    except Exception as e:
        logger.error(f"发送质量检查通知失败: {str(e)}")
