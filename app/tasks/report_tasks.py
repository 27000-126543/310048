from datetime import datetime, timedelta
from typing import Dict, Any, List, Tuple
import logging
import os
from pathlib import Path
from collections import defaultdict

from celery import Task
from sqlalchemy import select, func, and_, or_, case
import xlsxwriter

from app.tasks.celery_app import celery_app
from app.core.database import get_sync_db
from app.core.config import settings
from app.models.report import QualityReport, ReportExport, KPI, KPIData, ReportType
from app.models.case import Case, CaseStatus, CaseType
from app.models.user import Judge, User, Department
from app.models.execution import ExecutionTask

logger = logging.getLogger(__name__)

CASE_TYPE_NAMES = {
    CaseType.CIVIL: "民事",
    CaseType.CRIMINAL: "刑事",
    CaseType.ADMINISTRATIVE: "行政",
    CaseType.COMMERCIAL: "商事",
    CaseType.INTELLECTUAL_PROPERTY: "知识产权",
    CaseType.LABOR: "劳动争议",
    CaseType.MARRIAGE_FAMILY: "婚姻家庭",
    CaseType.PROPERTY: "物权",
    CaseType.CONTRACT: "合同",
    CaseType.TORT: "侵权",
    CaseType.OTHER: "其他"
}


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


def _get_period_range_sync(report_type: str, base_date: datetime = None) -> Tuple[datetime, datetime]:
    base_date = base_date or datetime.utcnow()

    if report_type == ReportType.DAILY:
        period_start = datetime(base_date.year, base_date.month, base_date.day)
        period_end = period_start + timedelta(days=1) - timedelta(seconds=1)
    elif report_type == ReportType.WEEKLY:
        weekday = base_date.weekday()
        period_start = datetime(base_date.year, base_date.month, base_date.day) - timedelta(days=weekday)
        period_end = period_start + timedelta(days=7) - timedelta(seconds=1)
    elif report_type == ReportType.MONTHLY:
        period_start = datetime(base_date.year, base_date.month, 1)
        if base_date.month == 12:
            period_end = datetime(base_date.year + 1, 1, 1) - timedelta(seconds=1)
        else:
            period_end = datetime(base_date.year, base_date.month + 1, 1) - timedelta(seconds=1)
    elif report_type == ReportType.QUARTERLY:
        quarter = (base_date.month - 1) // 3
        period_start = datetime(base_date.year, quarter * 3 + 1, 1)
        if quarter == 3:
            period_end = datetime(base_date.year + 1, 1, 1) - timedelta(seconds=1)
        else:
            period_end = datetime(base_date.year, quarter * 3 + 4, 1) - timedelta(seconds=1)
    elif report_type == ReportType.YEARLY:
        period_start = datetime(base_date.year, 1, 1)
        period_end = datetime(base_date.year + 1, 1, 1) - timedelta(seconds=1)
    else:
        period_start = base_date - timedelta(days=30)
        period_end = base_date

    return period_start, period_end


def _calculate_summary_sync(db, period_start: datetime, period_end: datetime) -> Dict[str, Any]:
    cases_stmt = (
        select(Case)
        .where(
            or_(
                Case.filing_date.between(period_start, period_end),
                Case.closed_date.between(period_start, period_end),
                and_(
                    Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                    Case.filing_date <= period_end
                )
            )
        )
    )
    cases_result = db.execute(cases_stmt)
    cases = cases_result.scalars().all()

    closed_cases = [c for c in cases if c.status == CaseStatus.CLOSED and c.closed_date and period_start <= c.closed_date <= period_end]

    total_filed = sum(1 for c in cases if c.filing_date and period_start <= c.filing_date <= period_end)
    total_accepted = sum(1 for c in cases if c.acceptance_date and period_start <= c.acceptance_date <= period_end)
    total_closed = len(closed_cases)
    total_pending = sum(1 for c in cases if c.status not in [CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN])

    if total_closed > 0:
        within_limit = sum(1 for c in closed_cases if c.actual_days and c.estimated_days and c.actual_days <= c.estimated_days)
        within_limit_rate = (within_limit / total_closed) * 100

        total_days = sum(c.actual_days or 0 for c in closed_cases)
        avg_days = total_days / total_closed

        mediation_count = sum(1 for c in closed_cases if c.extra_data and c.extra_data.get("mediation_success"))
        mediation_rate = (mediation_count / total_closed) * 100

        appeal_count = sum(1 for c in closed_cases if c.is_appealed)
        appeal_rate = (appeal_count / total_closed) * 100

        appeal_reversal_count = sum(1 for c in closed_cases if c.is_appealed and c.appeal_result == "reversed")
        appeal_reversal_rate = (appeal_reversal_count / appeal_count) * 100 if appeal_count > 0 else 0.0
    else:
        within_limit_rate = 0.0
        avg_days = 0.0
        mediation_rate = 0.0
        appeal_rate = 0.0
        appeal_reversal_rate = 0.0

    exec_stmt = (
        select(
            func.count(ExecutionTask.id),
            func.sum(case((ExecutionTask.status == "completed", 1), else_=0))
        )
        .where(ExecutionTask.created_at.between(period_start, period_end))
    )
    exec_result = db.execute(exec_stmt)
    exec_row = exec_result.one()
    exec_total = exec_row[0] or 0
    exec_completed = exec_row[1] or 0
    exec_completion_rate = (exec_completed / exec_total) * 100 if exec_total > 0 else 0.0

    return {
        "total_cases_filed": total_filed,
        "total_cases_accepted": total_accepted,
        "total_cases_closed": total_closed,
        "total_cases_pending": total_pending,
        "within_limit_closure_rate": round(within_limit_rate, 2),
        "average_closure_days": round(avg_days, 2),
        "mediation_rate": round(mediation_rate, 2),
        "appeal_rate": round(appeal_rate, 2),
        "appeal_reversal_rate": round(appeal_reversal_rate, 2),
        "execution_completion_rate": round(exec_completion_rate, 2)
    }


def _calculate_by_judge_sync(db, period_start: datetime, period_end: datetime) -> List[Dict[str, Any]]:
    closed_stmt = (
        select(Case)
        .where(
            and_(
                Case.status == CaseStatus.CLOSED,
                Case.closed_date.between(period_start, period_end)
            )
        )
    )
    closed_result = db.execute(closed_stmt)
    closed_cases = closed_result.scalars().all()

    judge_case_map: Dict[int, List[Case]] = defaultdict(list)
    for case in closed_cases:
        if case.judge_id:
            judge_case_map[case.judge_id].append(case)

    pending_stmt = (
        select(Case.judge_id, func.count(Case.id))
        .where(
            and_(
                Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                Case.filing_date <= period_end,
                Case.judge_id.isnot(None)
            )
        )
        .group_by(Case.judge_id)
    )
    pending_result = db.execute(pending_stmt)
    pending_map = {row[0]: row[1] for row in pending_result.all()}

    filed_stmt = (
        select(Case.judge_id, func.count(Case.id))
        .where(
            and_(
                Case.filing_date.between(period_start, period_end),
                Case.judge_id.isnot(None)
            )
        )
        .group_by(Case.judge_id)
    )
    filed_result = db.execute(filed_stmt)
    filed_map = {row[0]: row[1] for row in filed_result.all()}

    results = []
    for judge_id, cases in judge_case_map.items():
        judge = db.get(Judge, judge_id)
        if not judge:
            continue

        user = db.get(User, judge.user_id)
        department = db.get(Department, judge.department_id) if judge.department_id else None

        total_closed = len(cases)
        total_pending = pending_map.get(judge_id, 0)
        total_cases = total_closed + total_pending

        if total_closed > 0:
            within_limit = sum(1 for c in cases if c.actual_days and c.estimated_days and c.actual_days <= c.estimated_days)
            within_limit_rate = (within_limit / total_closed) * 100

            total_days = sum(c.actual_days or 0 for c in cases)
            avg_days = total_days / total_closed

            mediation_count = sum(1 for c in cases if c.extra_data and c.extra_data.get("mediation_success"))
            mediation_rate = (mediation_count / total_closed) * 100

            appeal_count = sum(1 for c in cases if c.is_appealed)
            appeal_rate = (appeal_count / total_closed) * 100

            appeal_reversal_count = sum(1 for c in cases if c.is_appealed and c.appeal_result == "reversed")
            appeal_reversal_rate = (appeal_reversal_count / appeal_count) * 100 if appeal_count > 0 else 0.0
        else:
            within_limit_rate = 0.0
            avg_days = 0.0
            mediation_rate = 0.0
            appeal_rate = 0.0
            appeal_reversal_rate = 0.0

        results.append({
            "judge_id": judge_id,
            "judge_name": user.full_name if user else "",
            "department_id": judge.department_id,
            "department_name": department.name if department else "",
            "total_cases": total_cases,
            "closed_cases": total_closed,
            "pending_cases": total_pending,
            "within_limit_closure_rate": round(within_limit_rate, 2),
            "average_closure_days": round(avg_days, 2),
            "mediation_rate": round(mediation_rate, 2),
            "appeal_rate": round(appeal_rate, 2),
            "appeal_reversal_rate": round(appeal_reversal_rate, 2)
        })

    results.sort(key=lambda x: x["closed_cases"], reverse=True)
    return results


def _calculate_by_case_type_sync(db, period_start: datetime, period_end: datetime) -> List[Dict[str, Any]]:
    closed_stmt = (
        select(Case)
        .where(
            and_(
                Case.status == CaseStatus.CLOSED,
                Case.closed_date.between(period_start, period_end)
            )
        )
    )
    closed_result = db.execute(closed_stmt)
    closed_cases = closed_result.scalars().all()

    case_type_map: Dict[str, List[Case]] = defaultdict(list)
    for case in closed_cases:
        ct_val = case.case_type.value if hasattr(case.case_type, 'value') else str(case.case_type)
        case_type_map[ct_val].append(case)

    pending_stmt = (
        select(Case.case_type, func.count(Case.id))
        .where(
            and_(
                Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                Case.filing_date <= period_end
            )
        )
        .group_by(Case.case_type)
    )
    pending_result = db.execute(pending_stmt)
    pending_map = {}
    for row in pending_result.all():
        ct, count = row
        ct_val = ct.value if hasattr(ct, 'value') else str(ct)
        pending_map[ct_val] = count

    filed_stmt = (
        select(Case.case_type, func.count(Case.id))
        .where(Case.filing_date.between(period_start, period_end))
        .group_by(Case.case_type)
    )
    filed_result = db.execute(filed_stmt)
    filed_map = {}
    for row in filed_result.all():
        ct, count = row
        ct_val = ct.value if hasattr(ct, 'value') else str(ct)
        filed_map[ct_val] = count

    results = []
    for case_type_val, cases in case_type_map.items():
        total_closed = len(cases)
        total_pending = pending_map.get(case_type_val, 0)
        total_cases = total_closed + total_pending

        if total_closed > 0:
            within_limit = sum(1 for c in cases if c.actual_days and c.estimated_days and c.actual_days <= c.estimated_days)
            within_limit_rate = (within_limit / total_closed) * 100

            total_days = sum(c.actual_days or 0 for c in cases)
            avg_days = total_days / total_closed

            mediation_count = sum(1 for c in cases if c.extra_data and c.extra_data.get("mediation_success"))
            mediation_rate = (mediation_count / total_closed) * 100
        else:
            within_limit_rate = 0.0
            avg_days = 0.0
            mediation_rate = 0.0

        try:
            case_type_enum = CaseType(case_type_val)
            case_type_name = CASE_TYPE_NAMES.get(case_type_enum, case_type_val)
        except ValueError:
            case_type_name = case_type_val

        results.append({
            "case_type": case_type_val,
            "case_type_name": case_type_name,
            "total_cases": total_cases,
            "closed_cases": total_closed,
            "pending_cases": total_pending,
            "within_limit_closure_rate": round(within_limit_rate, 2),
            "average_closure_days": round(avg_days, 2),
            "mediation_rate": round(mediation_rate, 2)
        })

    results.sort(key=lambda x: x["total_cases"], reverse=True)
    return results


def _calculate_by_department_sync(db, period_start: datetime, period_end: datetime) -> List[Dict[str, Any]]:
    judges_stmt = select(Judge).where(Judge.is_active == True)
    judges_result = db.execute(judges_stmt)
    judges = judges_result.scalars().all()

    dept_judge_map: Dict[int, List[int]] = defaultdict(list)
    for judge in judges:
        if judge.department_id:
            dept_judge_map[judge.department_id].append(judge.id)

    by_judge_stats = _calculate_by_judge_sync(db, period_start, period_end)
    judge_stats_map = {s["judge_id"]: s for s in by_judge_stats}

    results = []
    for dept_id, judge_ids in dept_judge_map.items():
        department = db.get(Department, dept_id)
        if not department:
            continue

        dept_stats = [judge_stats_map[jid] for jid in judge_ids if jid in judge_stats_map]

        if not dept_stats:
            results.append({
                "department_id": dept_id,
                "department_name": department.name,
                "judge_count": len(judge_ids),
                "total_cases": 0,
                "closed_cases": 0,
                "pending_cases": 0,
                "within_limit_closure_rate": 0.0,
                "average_closure_days": 0.0,
                "mediation_rate": 0.0
            })
            continue

        total_cases = sum(s["total_cases"] for s in dept_stats)
        total_closed = sum(s["closed_cases"] for s in dept_stats)
        total_pending = sum(s["pending_cases"] for s in dept_stats)

        weighted_within = sum(s["within_limit_closure_rate"] * s["closed_cases"] for s in dept_stats) / max(total_closed, 1)
        weighted_avg_days = sum(s["average_closure_days"] * s["closed_cases"] for s in dept_stats) / max(total_closed, 1)
        weighted_mediation = sum(s["mediation_rate"] * s["closed_cases"] for s in dept_stats) / max(total_closed, 1)

        results.append({
            "department_id": dept_id,
            "department_name": department.name,
            "judge_count": len(judge_ids),
            "total_cases": total_cases,
            "closed_cases": total_closed,
            "pending_cases": total_pending,
            "within_limit_closure_rate": round(weighted_within, 2),
            "average_closure_days": round(weighted_avg_days, 2),
            "mediation_rate": round(weighted_mediation, 2)
        })

    results.sort(key=lambda x: x["total_cases"], reverse=True)
    return results


def _analyze_quality_issues_sync(db, period_start: datetime, period_end: datetime) -> List[Dict[str, Any]]:
    closed_stmt = (
        select(Case)
        .where(
            and_(
                Case.status == CaseStatus.CLOSED,
                Case.closed_date.between(period_start, period_end)
            )
        )
    )
    closed_result = db.execute(closed_stmt)
    closed_cases = closed_result.scalars().all()

    issues = []
    if not closed_cases:
        return issues

    overdue_cases = [c for c in closed_cases if c.actual_days and c.estimated_days and c.actual_days > c.estimated_days]
    if overdue_cases:
        affected_judges = list({c.judge_id for c in overdue_cases if c.judge_id})
        issues.append({
            "issue_type": "overdue_closure",
            "description": f"超审限结案案件{len(overdue_cases)}件",
            "severity": "high" if len(overdue_cases) > len(closed_cases) * 0.1 else "medium",
            "case_count": len(overdue_cases),
            "affected_judges": affected_judges,
            "suggestions": ["优化案件流程管理", "合理分配审判资源", "建立超期预警机制"]
        })

    appeal_reversal_cases = [c for c in closed_cases if c.is_appealed and c.appeal_result == "reversed"]
    if appeal_reversal_cases:
        affected_judges = list({c.judge_id for c in appeal_reversal_cases if c.judge_id})
        issues.append({
            "issue_type": "high_reversal_rate",
            "description": f"上诉改判案件{len(appeal_reversal_cases)}件",
            "severity": "high" if len(appeal_reversal_cases) > 5 else "medium",
            "case_count": len(appeal_reversal_cases),
            "affected_judges": affected_judges,
            "suggestions": ["组织案件质量评查", "开展业务培训", "建立发改案件分析机制"]
        })

    return issues


def _analyze_case_backlog_sync(db, period_end: datetime) -> Dict[str, Any]:
    pending_stmt = (
        select(Case)
        .where(
            and_(
                Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                Case.filing_date <= period_end
            )
        )
    )
    pending_result = db.execute(pending_stmt)
    pending_cases = pending_result.scalars().all()

    distribution = {
        "less_30_days": 0,
        "30_60_days": 0,
        "60_90_days": 0,
        "90_180_days": 0,
        "over_180_days": 0
    }

    now = datetime.utcnow()
    for case in pending_cases:
        days = (now - case.filing_date).days if case.filing_date else 0
        if days < 30:
            distribution["less_30_days"] += 1
        elif days < 60:
            distribution["30_60_days"] += 1
        elif days < 90:
            distribution["60_90_days"] += 1
        elif days < 180:
            distribution["90_180_days"] += 1
        else:
            distribution["over_180_days"] += 1

    return {
        "total_pending": len(pending_cases),
        "distribution": distribution,
        "long_pending_count": distribution["over_180_days"]
    }


def _generate_recommendations_sync(summary: Dict[str, Any], quality_issues: List[Dict[str, Any]]) -> List[str]:
    recommendations = []

    if summary["within_limit_closure_rate"] < 85:
        recommendations.append("审限内结案率偏低，建议加强审限管理，清理长期未结案件")

    if summary["average_closure_days"] > 90:
        recommendations.append("平均审理天数过长，建议优化审判流程，提高办案效率")

    if summary["mediation_rate"] < 20:
        recommendations.append("调解率偏低，建议加强调解工作，发挥多元解纷机制作用")

    if summary["appeal_reversal_rate"] > 10:
        recommendations.append("上诉改判率偏高，建议开展案件质量评查，提升审判质量")

    for issue in quality_issues:
        if issue["severity"] == "high":
            recommendations.append(f"高风险问题：{issue['description']}，请立即处理")

    if not recommendations:
        recommendations.append("各项指标运行良好，继续保持")

    return recommendations


def _update_kpi_data_sync(
    db,
    summary: Dict[str, Any],
    by_judge: List[Dict[str, Any]],
    by_department: List[Dict[str, Any]],
    report_type: str,
    report_date: datetime
):
    period_type = report_type

    kpi_mappings = [
        ("within_limit_closure_rate", summary["within_limit_closure_rate"]),
        ("average_closure_days", summary["average_closure_days"]),
        ("mediation_rate", summary["mediation_rate"]),
        ("appeal_rate", summary["appeal_rate"]),
        ("appeal_reversal_rate", summary["appeal_reversal_rate"]),
        ("execution_completion_rate", summary["execution_completion_rate"]),
        ("closure_rate", (summary["total_cases_closed"] / max(summary["total_cases_closed"] + summary["total_cases_pending"], 1)) * 100),
        ("pending_cases_count", float(summary["total_cases_pending"])),
    ]

    for kpi_code, value in kpi_mappings:
        _create_or_update_kpi_data_sync(db, kpi_code, period_type, report_date, value)

    for stat in by_judge:
        judge_kpi_mappings = [
            ("within_limit_closure_rate", stat["within_limit_closure_rate"]),
            ("average_closure_days", stat["average_closure_days"]),
            ("mediation_rate", stat["mediation_rate"]),
            ("appeal_rate", stat["appeal_rate"]),
            ("appeal_reversal_rate", stat["appeal_reversal_rate"]),
        ]
        for kpi_code, value in judge_kpi_mappings:
            _create_or_update_kpi_data_sync(
                db, kpi_code, period_type, report_date, value,
                judge_id=stat["judge_id"],
                department_id=stat["department_id"]
            )

    for stat in by_department:
        dept_kpi_mappings = [
            ("within_limit_closure_rate", stat["within_limit_closure_rate"]),
            ("average_closure_days", stat["average_closure_days"]),
            ("mediation_rate", stat["mediation_rate"]),
        ]
        for kpi_code, value in dept_kpi_mappings:
            _create_or_update_kpi_data_sync(
                db, kpi_code, period_type, report_date, value,
                department_id=stat["department_id"]
            )


def _create_or_update_kpi_data_sync(
    db,
    kpi_code: str,
    period_type: str,
    period_date: datetime,
    actual_value: float,
    judge_id: int = None,
    department_id: int = None,
    case_type: str = None
):
    kpi_stmt = select(KPI).where(KPI.kpi_code == kpi_code)
    kpi_result = db.execute(kpi_stmt)
    kpi = kpi_result.scalar_one_or_none()

    if not kpi:
        return

    existing_stmt = (
        select(KPIData)
        .where(
            and_(
                KPIData.kpi_id == kpi.id,
                KPIData.period_type == period_type,
                KPIData.period_date == period_date,
                KPIData.judge_id == judge_id,
                KPIData.department_id == department_id,
                KPIData.case_type == case_type
            )
        )
    )
    existing_result = db.execute(existing_stmt)
    existing = existing_result.scalar_one_or_none()

    variance = None
    variance_percentage = None
    if kpi.target_value is not None:
        variance = actual_value - kpi.target_value
        variance_percentage = (variance / kpi.target_value) * 100 if kpi.target_value != 0 else None

    if existing:
        existing.actual_value = actual_value
        existing.target_value = kpi.target_value
        existing.variance = variance
        existing.variance_percentage = variance_percentage
        existing.calculated_at = datetime.utcnow()
    else:
        kpi_data = KPIData(
            kpi_id=kpi.id,
            period_type=period_type,
            period_date=period_date,
            judge_id=judge_id,
            department_id=department_id,
            case_type=case_type,
            actual_value=actual_value,
            target_value=kpi.target_value,
            variance=variance,
            variance_percentage=variance_percentage,
            calculated_at=datetime.utcnow()
        )
        db.add(kpi_data)


def _generate_quality_report_sync(
    db,
    report_type: str,
    report_date: datetime = None,
    period_start: datetime = None,
    period_end: datetime = None,
    generated_by: int = None
) -> QualityReport:
    report_date = report_date or datetime.utcnow()

    if not period_start or not period_end:
        period_start, period_end = _get_period_range_sync(report_type, report_date)

    summary = _calculate_summary_sync(db, period_start, period_end)
    by_judge = _calculate_by_judge_sync(db, period_start, period_end)
    by_case_type = _calculate_by_case_type_sync(db, period_start, period_end)
    by_department = _calculate_by_department_sync(db, period_start, period_end)
    quality_issues = _analyze_quality_issues_sync(db, period_start, period_end)
    backlog = _analyze_case_backlog_sync(db, period_end)
    recommendations = _generate_recommendations_sync(summary, quality_issues)

    from app.models.case import RiskAlert
    risk_stmt = (
        select(RiskAlert)
        .where(
            and_(
                RiskAlert.is_resolved == False,
                RiskAlert.created_at <= period_end
            )
        )
        .order_by(RiskAlert.created_at.desc())
        .limit(20)
    )
    risk_result = db.execute(risk_stmt)
    risk_alerts = [
        {
            "alert_type": a.alert_type,
            "alert_level": a.alert_level,
            "title": a.title,
            "message": a.message,
            "case_id": a.case_id,
            "judge_id": a.judge_id,
            "department_id": a.department_id,
            "actual_value": a.actual_value,
            "threshold_value": a.threshold_value
        }
        for a in risk_result.scalars().all()
    ]

    report = QualityReport(
        report_type=report_type,
        report_date=report_date,
        period_start=period_start,
        period_end=period_end,
        generated_by=generated_by,
        summary=summary,
        by_judge=by_judge,
        by_case_type=by_case_type,
        by_department=by_department,
        total_cases_filed=summary["total_cases_filed"],
        total_cases_accepted=summary["total_cases_accepted"],
        total_cases_closed=summary["total_cases_closed"],
        total_cases_pending=summary["total_cases_pending"],
        within_limit_closure_rate=summary["within_limit_closure_rate"],
        average_closure_days=summary["average_closure_days"],
        mediation_rate=summary["mediation_rate"],
        appeal_rate=summary["appeal_rate"],
        appeal_reversal_rate=summary["appeal_reversal_rate"],
        execution_completion_rate=summary["execution_completion_rate"],
        case_backlog_distribution=backlog,
        quality_issues=quality_issues,
        risk_alerts=risk_alerts,
        recommendations=recommendations,
        judge_statistics=by_judge,
        case_type_statistics=by_case_type,
        department_statistics=by_department
    )

    db.add(report)
    db.flush()

    _update_kpi_data_sync(db, summary, by_judge, by_department, report_type, report_date)

    return report


def _generate_excel_export_sync(db, export_id: int) -> str:
    export = db.get(ReportExport, export_id)
    if not export:
        raise ValueError(f"导出记录不存在: {export_id}")

    export.status = "processing"
    export.started_at = datetime.utcnow()
    db.flush()

    try:
        params = export.parameters or {}
        year = params.get("year") or datetime.utcnow().year
        period_start = params.get("period_start") or datetime(year, 1, 1)
        period_end = params.get("period_end") or datetime(year, 12, 31, 23, 59, 59)

        if isinstance(period_start, str):
            period_start = datetime.fromisoformat(period_start.replace('Z', '+00:00'))
        if isinstance(period_end, str):
            period_end = datetime.fromisoformat(period_end.replace('Z', '+00:00'))

        upload_dir = Path(settings.UPLOAD_DIR) / "exports"
        upload_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"quality_report_{year}_{timestamp}.xlsx"
        file_path = str(upload_dir / filename)

        workbook = xlsxwriter.Workbook(file_path)

        header_format = workbook.add_format({
            'bold': True,
            'bg_color': '#4472C4',
            'font_color': 'white',
            'align': 'center',
            'valign': 'vcenter',
            'border': 1
        })

        title_format = workbook.add_format({
            'bold': True,
            'font_size': 14,
            'align': 'left',
            'valign': 'vcenter'
        })

        cell_format = workbook.add_format({
            'align': 'center',
            'valign': 'vcenter',
            'border': 1
        })

        percent_format = workbook.add_format({
            'align': 'center',
            'valign': 'vcenter',
            'border': 1,
            'num_format': '0.00"%"'
        })

        number_format = workbook.add_format({
            'align': 'center',
            'valign': 'vcenter',
            'border': 1,
            'num_format': '0.00'
        })

        summary = _calculate_summary_sync(db, period_start, period_end)

        summary_sheet = workbook.add_worksheet('汇总概览')
        summary_sheet.set_column('A:B', 30)
        summary_sheet.set_column('C:C', 20)

        summary_sheet.merge_range('A1:C1', f'{year}年度审判质效汇总分析', title_format)

        summary_data = [
            ['指标名称', '指标值', '目标值'],
            ['新收案件数', summary["total_cases_filed"], '-'],
            ['结案案件数', summary["total_cases_closed"], '-'],
            ['未结案件数', summary["total_cases_pending"], '-'],
            ['审限内结案率(%)', summary["within_limit_closure_rate"], 95.0],
            ['平均审理天数', summary["average_closure_days"], 60.0],
            ['调解率(%)', summary["mediation_rate"], 35.0],
            ['上诉率(%)', summary["appeal_rate"], 15.0],
            ['上诉改判率(%)', summary["appeal_reversal_rate"], 5.0],
            ['执行完成率(%)', summary["execution_completion_rate"], 85.0],
        ]

        for row_idx, row_data in enumerate(summary_data):
            for col_idx, value in enumerate(row_data):
                if row_idx == 0:
                    summary_sheet.write(row_idx + 1, col_idx, value, header_format)
                else:
                    fmt = percent_format if '%' in str(row_data[0]) and col_idx > 0 else cell_format
                    if isinstance(value, (int, float)) and col_idx > 0:
                        summary_sheet.write(row_idx + 1, col_idx, value, fmt)
                    else:
                        summary_sheet.write(row_idx + 1, col_idx, value, cell_format)

        include_judge = params.get("include_judge", True)
        include_case_type = params.get("include_case_type", True)
        include_department = params.get("include_department", True)

        by_judge = []
        if include_judge:
            by_judge = _calculate_by_judge_sync(db, period_start, period_end)
            judge_sheet = workbook.add_worksheet('法官维度')
            judge_sheet.set_column('A:I', 15)
            judge_sheet.set_column('B:B', 20)

            judge_headers = ['法官ID', '法官姓名', '所属庭室', '案件总数', '结案数', '未结案数',
                            '审限内结案率(%)', '平均审理天数', '调解率(%)']

            for col_idx, header in enumerate(judge_headers):
                judge_sheet.write(0, col_idx, header, header_format)

            for row_idx, stat in enumerate(by_judge, start=1):
                judge_sheet.write(row_idx, 0, stat["judge_id"], cell_format)
                judge_sheet.write(row_idx, 1, stat["judge_name"], cell_format)
                judge_sheet.write(row_idx, 2, stat["department_name"], cell_format)
                judge_sheet.write(row_idx, 3, stat["total_cases"], cell_format)
                judge_sheet.write(row_idx, 4, stat["closed_cases"], cell_format)
                judge_sheet.write(row_idx, 5, stat["pending_cases"], cell_format)
                judge_sheet.write(row_idx, 6, stat["within_limit_closure_rate"], percent_format)
                judge_sheet.write(row_idx, 7, stat["average_closure_days"], number_format)
                judge_sheet.write(row_idx, 8, stat["mediation_rate"], percent_format)

        if include_case_type:
            by_case_type = _calculate_by_case_type_sync(db, period_start, period_end)
            ct_sheet = workbook.add_worksheet('案由维度')
            ct_sheet.set_column('A:G', 18)

            ct_headers = ['案件类型', '类型名称', '案件总数', '结案数', '未结案数',
                         '审限内结案率(%)', '平均审理天数']

            for col_idx, header in enumerate(ct_headers):
                ct_sheet.write(0, col_idx, header, header_format)

            for row_idx, stat in enumerate(by_case_type, start=1):
                ct_sheet.write(row_idx, 0, stat["case_type"], cell_format)
                ct_sheet.write(row_idx, 1, stat["case_type_name"], cell_format)
                ct_sheet.write(row_idx, 2, stat["total_cases"], cell_format)
                ct_sheet.write(row_idx, 3, stat["closed_cases"], cell_format)
                ct_sheet.write(row_idx, 4, stat["pending_cases"], cell_format)
                ct_sheet.write(row_idx, 5, stat["within_limit_closure_rate"], percent_format)
                ct_sheet.write(row_idx, 6, stat["average_closure_days"], number_format)

        if include_department:
            by_department = _calculate_by_department_sync(db, period_start, period_end)
            dept_sheet = workbook.add_worksheet('庭室维度')
            dept_sheet.set_column('A:H', 18)

            dept_headers = ['庭室ID', '庭室名称', '法官人数', '案件总数', '结案数', '未结案数',
                           '审限内结案率(%)', '平均审理天数']

            for col_idx, header in enumerate(dept_headers):
                dept_sheet.write(0, col_idx, header, header_format)

            for row_idx, stat in enumerate(by_department, start=1):
                dept_sheet.write(row_idx, 0, stat["department_id"], cell_format)
                dept_sheet.write(row_idx, 1, stat["department_name"], cell_format)
                dept_sheet.write(row_idx, 2, stat["judge_count"], cell_format)
                dept_sheet.write(row_idx, 3, stat["total_cases"], cell_format)
                dept_sheet.write(row_idx, 4, stat["closed_cases"], cell_format)
                dept_sheet.write(row_idx, 5, stat["pending_cases"], cell_format)
                dept_sheet.write(row_idx, 6, stat["within_limit_closure_rate"], percent_format)
                dept_sheet.write(row_idx, 7, stat["average_closure_days"], number_format)

        kpi_sheet = workbook.add_worksheet('月度趋势')
        kpi_sheet.set_column('A:H', 15)

        kpi_headers = ['月份', '结案数', '审限内结案率(%)', '平均审理天数',
                      '调解率(%)', '上诉率(%)', '改判率(%)', '未结案数']

        for col_idx, header in enumerate(kpi_headers):
            kpi_sheet.write(0, col_idx, header, header_format)

        for month in range(1, 13):
            month_start = datetime(year, month, 1)
            if month == 12:
                month_end = datetime(year + 1, 1, 1) - timedelta(seconds=1)
            else:
                month_end = datetime(year, month + 1, 1) - timedelta(seconds=1)

            month_summary = _calculate_summary_sync(db, month_start, month_end)

            row_idx = month
            kpi_sheet.write(row_idx, 0, f'{year}-{month:02d}', cell_format)
            kpi_sheet.write(row_idx, 1, month_summary["total_cases_closed"], cell_format)
            kpi_sheet.write(row_idx, 2, month_summary["within_limit_closure_rate"], percent_format)
            kpi_sheet.write(row_idx, 3, month_summary["average_closure_days"], number_format)
            kpi_sheet.write(row_idx, 4, month_summary["mediation_rate"], percent_format)
            kpi_sheet.write(row_idx, 5, month_summary["appeal_rate"], percent_format)
            kpi_sheet.write(row_idx, 6, month_summary["appeal_reversal_rate"], percent_format)
            kpi_sheet.write(row_idx, 7, month_summary["total_cases_pending"], cell_format)

        if len(by_judge) > 0:
            chart_sheet = workbook.add_worksheet('图表分析')

            chart1 = workbook.add_chart({'type': 'column'})
            chart1.add_series({
                'name': '结案数',
                'categories': ['法官维度', 1, 1, min(10, len(by_judge)), 1],
                'values': ['法官维度', 1, 4, min(10, len(by_judge)), 4],
            })
            chart1.set_title({'name': '法官结案数排名(Top10)'})
            chart1.set_x_axis({'name': '法官'})
            chart1.set_y_axis({'name': '案件数'})
            chart_sheet.insert_chart('A1', chart1, {'x_scale': 1.5, 'y_scale': 1.5})

            chart2 = workbook.add_chart({'type': 'line'})
            chart2.add_series({
                'name': '审限内结案率',
                'categories': ['月度趋势', 1, 0, 12, 0],
                'values': ['月度趋势', 1, 2, 12, 2],
                'marker': {'type': 'circle'},
            })
            chart2.add_series({
                'name': '调解率',
                'categories': ['月度趋势', 1, 0, 12, 0],
                'values': ['月度趋势', 1, 4, 12, 4],
                'marker': {'type': 'square'},
            })
            chart2.set_title({'name': f'{year}年度核心指标月度趋势'})
            chart2.set_x_axis({'name': '月份'})
            chart2.set_y_axis({'name': '百分比(%)', 'max': 100})
            chart_sheet.insert_chart('A20', chart2, {'x_scale': 1.5, 'y_scale': 1.5})

        workbook.close()

        file_size = os.path.getsize(file_path) if os.path.exists(file_path) else None

        export.status = "completed"
        export.file_path = file_path
        export.file_size = file_size
        export.completed_at = datetime.utcnow()
        db.commit()

        return file_path
    except Exception as e:
        logger.error(f"生成Excel导出失败: {str(e)}")
        export.status = "failed"
        export.error_message = str(e)
        export.completed_at = datetime.utcnow()
        db.commit()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_daily_report")
def generate_daily_report(self):
    db = self.db
    logger.info("开始生成每日质效报告")

    try:
        report = _generate_quality_report_sync(
            db,
            report_type=ReportType.DAILY.value,
            report_date=datetime.utcnow()
        )
        db.commit()
        logger.info(f"每日质效报告生成完成: report_id={report.id}")

        return {
            "report_id": report.id,
            "report_type": report.report_type,
            "report_date": report.report_date.isoformat(),
            "total_cases_closed": report.total_cases_closed,
            "within_limit_closure_rate": report.within_limit_closure_rate
        }
    except Exception as e:
        logger.error(f"生成每日质效报告失败: {str(e)}")
        db.rollback()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_weekly_report")
def generate_weekly_report(self):
    db = self.db
    logger.info("开始生成每周质效报告")

    try:
        report = _generate_quality_report_sync(
            db,
            report_type=ReportType.WEEKLY.value,
            report_date=datetime.utcnow()
        )
        db.commit()
        logger.info(f"每周质效报告生成完成: report_id={report.id}")

        return {
            "report_id": report.id,
            "report_type": report.report_type,
            "report_date": report.report_date.isoformat(),
            "total_cases_closed": report.total_cases_closed,
            "within_limit_closure_rate": report.within_limit_closure_rate
        }
    except Exception as e:
        logger.error(f"生成每周质效报告失败: {str(e)}")
        db.rollback()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_monthly_report")
def generate_monthly_report(self):
    db = self.db
    logger.info("开始生成每月质效报告")

    try:
        report = _generate_quality_report_sync(
            db,
            report_type=ReportType.MONTHLY.value,
            report_date=datetime.utcnow()
        )
        db.commit()
        logger.info(f"每月质效报告生成完成: report_id={report.id}")

        return {
            "report_id": report.id,
            "report_type": report.report_type,
            "report_date": report.report_date.isoformat(),
            "total_cases_closed": report.total_cases_closed,
            "within_limit_closure_rate": report.within_limit_closure_rate
        }
    except Exception as e:
        logger.error(f"生成每月质效报告失败: {str(e)}")
        db.rollback()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_quarterly_report")
def generate_quarterly_report(self):
    db = self.db
    logger.info("开始生成每季度质效报告")

    try:
        report = _generate_quality_report_sync(
            db,
            report_type=ReportType.QUARTERLY.value,
            report_date=datetime.utcnow()
        )
        db.commit()
        logger.info(f"每季度质效报告生成完成: report_id={report.id}")

        return {
            "report_id": report.id,
            "report_type": report.report_type,
            "report_date": report.report_date.isoformat(),
            "total_cases_closed": report.total_cases_closed,
            "within_limit_closure_rate": report.within_limit_closure_rate
        }
    except Exception as e:
        logger.error(f"生成每季度质效报告失败: {str(e)}")
        db.rollback()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_yearly_report")
def generate_yearly_report(self):
    db = self.db
    logger.info("开始生成每年质效报告")

    try:
        report = _generate_quality_report_sync(
            db,
            report_type=ReportType.YEARLY.value,
            report_date=datetime.utcnow()
        )
        db.commit()
        logger.info(f"每年质效报告生成完成: report_id={report.id}")

        return {
            "report_id": report.id,
            "report_type": report.report_type,
            "report_date": report.report_date.isoformat(),
            "total_cases_closed": report.total_cases_closed,
            "within_limit_closure_rate": report.within_limit_closure_rate
        }
    except Exception as e:
        logger.error(f"生成每年质效报告失败: {str(e)}")
        db.rollback()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_excel_export")
def generate_excel_export(self, export_id: int):
    db = self.db
    logger.info(f"开始生成Excel导出: export_id={export_id}")

    try:
        file_path = _generate_excel_export_sync(db, export_id)
        logger.info(f"Excel导出生成完成: export_id={export_id}, file_path={file_path}")

        return {
            "export_id": export_id,
            "file_path": file_path,
            "status": "completed"
        }
    except Exception as e:
        logger.error(f"生成Excel导出失败: export_id={export_id}, error={str(e)}")
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.update_kpi_data")
def update_kpi_data(self, period_type: str = "daily"):
    db = self.db
    logger.info(f"开始更新KPI数据: period_type={period_type}")

    try:
        now = datetime.utcnow()
        period_start, period_end = _get_period_range_sync(period_type, now)

        summary = _calculate_summary_sync(db, period_start, period_end)
        by_judge = _calculate_by_judge_sync(db, period_start, period_end)
        by_department = _calculate_by_department_sync(db, period_start, period_end)

        _update_kpi_data_sync(db, summary, by_judge, by_department, period_type, now)
        db.commit()

        updated_count = len(by_judge) * 5 + len(by_department) * 3 + 8
        logger.info(f"KPI数据更新完成: period_type={period_type}, updated_count={updated_count}")

        return {
            "period_type": period_type,
            "updated_count": updated_count,
            "within_limit_closure_rate": summary["within_limit_closure_rate"]
        }
    except Exception as e:
        logger.error(f"更新KPI数据失败: {str(e)}")
        db.rollback()
        raise


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.report_tasks.generate_custom_report")
def generate_custom_report(self, report_type: str, period_start_str: str, period_end_str: str, generated_by: int = None):
    db = self.db
    logger.info(f"开始生成自定义报告: report_type={report_type}")

    try:
        period_start = datetime.fromisoformat(period_start_str.replace('Z', '+00:00'))
        period_end = datetime.fromisoformat(period_end_str.replace('Z', '+00:00'))

        report = _generate_quality_report_sync(
            db,
            report_type=report_type,
            report_date=datetime.utcnow(),
            period_start=period_start,
            period_end=period_end,
            generated_by=generated_by
        )
        db.commit()
        logger.info(f"自定义报告生成完成: report_id={report.id}")

        return {
            "report_id": report.id,
            "report_type": report.report_type,
            "report_date": report.report_date.isoformat(),
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "total_cases_closed": report.total_cases_closed
        }
    except Exception as e:
        logger.error(f"生成自定义报告失败: {str(e)}")
        db.rollback()
        raise
