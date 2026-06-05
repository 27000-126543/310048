from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from collections import defaultdict
import os
import logging
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, case
import xlsxwriter

from app.models.report import QualityReport, ReportExport, KPI, KPIData, ReportType
from app.models.case import Case, CaseStatus, CaseType
from app.models.user import Judge, User, Department
from app.models.execution import ExecutionTask
from app.schemas.report import (
    ReportSummary, JudgeStatistics, CaseTypeStatistics, DepartmentStatistics,
    QualityIssue, RiskAlertItem, KPICreate, KPIUpdate, KPIDataCreate,
    ReportExportRequest, QualityReportCreate, ReportGenerateRequest
)
from app.core.config import settings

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

DEFAULT_KPI_DEFINITIONS = [
    {"kpi_code": "within_limit_closure_rate", "name": "审限内结案率", "category": "efficiency",
     "unit": "%", "target_value": 95.0, "warning_threshold": 85.0,
     "calculation_formula": "审限内结案数 / 结案总数 × 100"},
    {"kpi_code": "average_closure_days", "name": "平均审理天数", "category": "efficiency",
     "unit": "天", "target_value": 60.0, "warning_threshold": 90.0,
     "calculation_formula": "案件审理天数总和 / 结案总数"},
    {"kpi_code": "mediation_rate", "name": "调解率", "category": "effectiveness",
     "unit": "%", "target_value": 35.0, "warning_threshold": 20.0,
     "calculation_formula": "调解结案数 / 结案总数 × 100"},
    {"kpi_code": "appeal_rate", "name": "上诉率", "category": "quality",
     "unit": "%", "target_value": 15.0, "warning_threshold": 25.0,
     "calculation_formula": "上诉案件数 / 结案总数 × 100"},
    {"kpi_code": "appeal_reversal_rate", "name": "上诉改判率", "category": "quality",
     "unit": "%", "target_value": 5.0, "warning_threshold": 10.0,
     "calculation_formula": "上诉改判案件数 / 上诉案件总数 × 100"},
    {"kpi_code": "execution_completion_rate", "name": "执行完成率", "category": "efficiency",
     "unit": "%", "target_value": 85.0, "warning_threshold": 70.0,
     "calculation_formula": "已执行完成案件数 / 执行案件总数 × 100"},
    {"kpi_code": "closure_rate", "name": "结案率", "category": "efficiency",
     "unit": "%", "target_value": 80.0, "warning_threshold": 60.0,
     "calculation_formula": "结案数 / (结案数 + 未结案数) × 100"},
    {"kpi_code": "pending_cases_count", "name": "未结案件数", "category": "efficiency",
     "unit": "件", "target_value": 50.0, "warning_threshold": 100.0,
     "calculation_formula": "当前未结案件数量"},
]


class ReportService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _get_period_range(self, report_type: ReportType, base_date: Optional[datetime] = None) -> Tuple[datetime, datetime]:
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

    async def _get_cases_by_period(self, period_start: datetime, period_end: datetime) -> List[Case]:
        stmt = (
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
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def _get_closed_cases_by_period(self, period_start: datetime, period_end: datetime) -> List[Case]:
        stmt = (
            select(Case)
            .where(
                and_(
                    Case.status == CaseStatus.CLOSED,
                    Case.closed_date.between(period_start, period_end)
                )
            )
        )
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def calculate_summary(self, period_start: datetime, period_end: datetime) -> ReportSummary:
        cases = await self._get_cases_by_period(period_start, period_end)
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
        exec_result = await self.db.execute(exec_stmt)
        exec_total, exec_completed = exec_result.one()
        exec_completion_rate = (exec_completed / exec_total) * 100 if exec_total and exec_total > 0 else 0.0

        return ReportSummary(
            total_cases_filed=total_filed,
            total_cases_accepted=total_accepted,
            total_cases_closed=total_closed,
            total_cases_pending=total_pending,
            within_limit_closure_rate=round(within_limit_rate, 2),
            average_closure_days=round(avg_days, 2),
            mediation_rate=round(mediation_rate, 2),
            appeal_rate=round(appeal_rate, 2),
            appeal_reversal_rate=round(appeal_reversal_rate, 2),
            execution_completion_rate=round(exec_completion_rate, 2)
        )

    async def calculate_by_judge(self, period_start: datetime, period_end: datetime) -> List[JudgeStatistics]:
        closed_cases = await self._get_closed_cases_by_period(period_start, period_end)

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
        pending_result = await self.db.execute(pending_stmt)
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
        filed_result = await self.db.execute(filed_stmt)
        filed_map = {row[0]: row[1] for row in filed_result.all()}

        results = []
        for judge_id, cases in judge_case_map.items():
            judge = await self.db.get(Judge, judge_id)
            if not judge:
                continue

            user = await self.db.get(User, judge.user_id)
            department = await self.db.get(Department, judge.department_id) if judge.department_id else None

            total_closed = len(cases)
            total_pending = pending_map.get(judge_id, 0)
            total_filed = filed_map.get(judge_id, 0)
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

            results.append(JudgeStatistics(
                judge_id=judge_id,
                judge_name=user.full_name if user else "",
                department_id=judge.department_id,
                department_name=department.name if department else "",
                total_cases=total_cases,
                closed_cases=total_closed,
                pending_cases=total_pending,
                within_limit_closure_rate=round(within_limit_rate, 2),
                average_closure_days=round(avg_days, 2),
                mediation_rate=round(mediation_rate, 2),
                appeal_rate=round(appeal_rate, 2),
                appeal_reversal_rate=round(appeal_reversal_rate, 2)
            ))

        results.sort(key=lambda x: x.closed_cases, reverse=True)
        return results

    async def calculate_by_case_type(self, period_start: datetime, period_end: datetime) -> List[CaseTypeStatistics]:
        closed_cases = await self._get_closed_cases_by_period(period_start, period_end)

        case_type_map: Dict[str, List[Case]] = defaultdict(list)
        for case in closed_cases:
            case_type_map[case.case_type.value if hasattr(case.case_type, 'value') else str(case.case_type)].append(case)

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
        pending_result = await self.db.execute(pending_stmt)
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
        filed_result = await self.db.execute(filed_stmt)
        filed_map = {}
        for row in filed_result.all():
            ct, count = row
            ct_val = ct.value if hasattr(ct, 'value') else str(ct)
            filed_map[ct_val] = count

        results = []
        for case_type_val, cases in case_type_map.items():
            total_closed = len(cases)
            total_pending = pending_map.get(case_type_val, 0)
            total_filed = filed_map.get(case_type_val, 0)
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

            results.append(CaseTypeStatistics(
                case_type=case_type_val,
                case_type_name=case_type_name,
                total_cases=total_cases,
                closed_cases=total_closed,
                pending_cases=total_pending,
                within_limit_closure_rate=round(within_limit_rate, 2),
                average_closure_days=round(avg_days, 2),
                mediation_rate=round(mediation_rate, 2)
            ))

        results.sort(key=lambda x: x.total_cases, reverse=True)
        return results

    async def calculate_by_department(self, period_start: datetime, period_end: datetime) -> List[DepartmentStatistics]:
        judges_stmt = select(Judge).where(Judge.is_active == True)
        judges_result = await self.db.execute(judges_stmt)
        judges = judges_result.scalars().all()

        dept_judge_map: Dict[int, List[int]] = defaultdict(list)
        for judge in judges:
            if judge.department_id:
                dept_judge_map[judge.department_id].append(judge.id)

        by_judge_stats = await self.calculate_by_judge(period_start, period_end)
        judge_stats_map = {s.judge_id: s for s in by_judge_stats}

        results = []
        for dept_id, judge_ids in dept_judge_map.items():
            department = await self.db.get(Department, dept_id)
            if not department:
                continue

            dept_stats = [judge_stats_map[jid] for jid in judge_ids if jid in judge_stats_map]

            if not dept_stats:
                results.append(DepartmentStatistics(
                    department_id=dept_id,
                    department_name=department.name,
                    judge_count=len(judge_ids),
                    total_cases=0,
                    closed_cases=0,
                    pending_cases=0,
                    within_limit_closure_rate=0.0,
                    average_closure_days=0.0,
                    mediation_rate=0.0
                ))
                continue

            total_cases = sum(s.total_cases for s in dept_stats)
            total_closed = sum(s.closed_cases for s in dept_stats)
            total_pending = sum(s.pending_cases for s in dept_stats)

            weighted_within = sum(s.within_limit_closure_rate * s.closed_cases for s in dept_stats) / max(total_closed, 1)
            weighted_avg_days = sum(s.average_closure_days * s.closed_cases for s in dept_stats) / max(total_closed, 1)
            weighted_mediation = sum(s.mediation_rate * s.closed_cases for s in dept_stats) / max(total_closed, 1)

            results.append(DepartmentStatistics(
                department_id=dept_id,
                department_name=department.name,
                judge_count=len(judge_ids),
                total_cases=total_cases,
                closed_cases=total_closed,
                pending_cases=total_pending,
                within_limit_closure_rate=round(weighted_within, 2),
                average_closure_days=round(weighted_avg_days, 2),
                mediation_rate=round(weighted_mediation, 2)
            ))

        results.sort(key=lambda x: x.total_cases, reverse=True)
        return results

    async def analyze_quality_issues(self, period_start: datetime, period_end: datetime) -> List[QualityIssue]:
        closed_cases = await self._get_closed_cases_by_period(period_start, period_end)
        issues = []

        if not closed_cases:
            return issues

        overdue_cases = [c for c in closed_cases if c.actual_days and c.estimated_days and c.actual_days > c.estimated_days]
        if overdue_cases:
            affected_judges = list({c.judge_id for c in overdue_cases if c.judge_id})
            issues.append(QualityIssue(
                issue_type="overdue_closure",
                description=f"超审限结案案件{len(overdue_cases)}件",
                severity="high" if len(overdue_cases) > len(closed_cases) * 0.1 else "medium",
                case_count=len(overdue_cases),
                affected_judges=affected_judges,
                suggestions=["优化案件流程管理", "合理分配审判资源", "建立超期预警机制"]
            ))

        appeal_reversal_cases = [c for c in closed_cases if c.is_appealed and c.appeal_result == "reversed"]
        if appeal_reversal_cases:
            affected_judges = list({c.judge_id for c in appeal_reversal_cases if c.judge_id})
            issues.append(QualityIssue(
                issue_type="high_reversal_rate",
                description=f"上诉改判案件{len(appeal_reversal_cases)}件",
                severity="high" if len(appeal_reversal_cases) > 5 else "medium",
                case_count=len(appeal_reversal_cases),
                affected_judges=affected_judges,
                suggestions=["组织案件质量评查", "开展业务培训", "建立发改案件分析机制"]
            ))

        return issues

    async def analyze_case_backlog(self, period_end: datetime) -> Dict[str, Any]:
        stmt = (
            select(Case)
            .where(
                and_(
                    Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                    Case.filing_date <= period_end
                )
            )
        )
        result = await self.db.execute(stmt)
        pending_cases = result.scalars().all()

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

    async def _get_active_risks(self, period_end: datetime) -> List[RiskAlertItem]:
        from app.models.case import RiskAlert
        stmt = (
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
        result = await self.db.execute(stmt)
        alerts = result.scalars().all()

        return [
            RiskAlertItem(
                alert_type=a.alert_type,
                alert_level=a.alert_level,
                title=a.title,
                message=a.message,
                case_id=a.case_id,
                judge_id=a.judge_id,
                department_id=a.department_id,
                actual_value=a.actual_value,
                threshold_value=a.threshold_value
            )
            for a in alerts
        ]

    async def _generate_recommendations(self, summary: ReportSummary, quality_issues: List[QualityIssue]) -> List[str]:
        recommendations = []

        if summary.within_limit_closure_rate < 85:
            recommendations.append("审限内结案率偏低，建议加强审限管理，清理长期未结案件")

        if summary.average_closure_days > 90:
            recommendations.append("平均审理天数过长，建议优化审判流程，提高办案效率")

        if summary.mediation_rate < 20:
            recommendations.append("调解率偏低，建议加强调解工作，发挥多元解纷机制作用")

        if summary.appeal_reversal_rate > 10:
            recommendations.append("上诉改判率偏高，建议开展案件质量评查，提升审判质量")

        for issue in quality_issues:
            if issue.severity == "high":
                recommendations.append(f"高风险问题：{issue.description}，请立即处理")

        if not recommendations:
            recommendations.append("各项指标运行良好，继续保持")

        return recommendations

    async def generate_quality_report(
        self,
        report_type: ReportType,
        report_date: Optional[datetime] = None,
        period_start: Optional[datetime] = None,
        period_end: Optional[datetime] = None,
        generated_by: Optional[int] = None
    ) -> QualityReport:
        report_date = report_date or datetime.utcnow()

        if not period_start or not period_end:
            period_start, period_end = self._get_period_range(report_type, report_date)

        summary = await self.calculate_summary(period_start, period_end)
        by_judge = await self.calculate_by_judge(period_start, period_end)
        by_case_type = await self.calculate_by_case_type(period_start, period_end)
        by_department = await self.calculate_by_department(period_start, period_end)
        quality_issues = await self.analyze_quality_issues(period_start, period_end)
        backlog = await self.analyze_case_backlog(period_end)
        risk_alerts = await self._get_active_risks(period_end)
        recommendations = await self._generate_recommendations(summary, quality_issues)

        report = QualityReport(
            report_type=report_type.value,
            report_date=report_date,
            period_start=period_start,
            period_end=period_end,
            generated_by=generated_by,
            summary=summary.model_dump(),
            by_judge=[s.model_dump() for s in by_judge],
            by_case_type=[s.model_dump() for s in by_case_type],
            by_department=[s.model_dump() for s in by_department],
            total_cases_filed=summary.total_cases_filed,
            total_cases_accepted=summary.total_cases_accepted,
            total_cases_closed=summary.total_cases_closed,
            total_cases_pending=summary.total_cases_pending,
            within_limit_closure_rate=summary.within_limit_closure_rate,
            average_closure_days=summary.average_closure_days,
            mediation_rate=summary.mediation_rate,
            appeal_rate=summary.appeal_rate,
            appeal_reversal_rate=summary.appeal_reversal_rate,
            execution_completion_rate=summary.execution_completion_rate,
            case_backlog_distribution=backlog,
            quality_issues=[i.model_dump() for i in quality_issues],
            risk_alerts=[a.model_dump() for a in risk_alerts],
            recommendations=recommendations,
            judge_statistics=[s.model_dump() for s in by_judge],
            case_type_statistics=[s.model_dump() for s in by_case_type],
            department_statistics=[s.model_dump() for s in by_department]
        )

        self.db.add(report)
        await self.db.flush()

        await self._update_kpi_data(summary, by_judge, by_department, report_type, report_date)

        return report

    async def _update_kpi_data(
        self,
        summary: ReportSummary,
        by_judge: List[JudgeStatistics],
        by_department: List[DepartmentStatistics],
        report_type: ReportType,
        report_date: datetime
    ):
        period_type = report_type.value

        kpi_mappings = [
            ("within_limit_closure_rate", summary.within_limit_closure_rate),
            ("average_closure_days", summary.average_closure_days),
            ("mediation_rate", summary.mediation_rate),
            ("appeal_rate", summary.appeal_rate),
            ("appeal_reversal_rate", summary.appeal_reversal_rate),
            ("execution_completion_rate", summary.execution_completion_rate),
            ("closure_rate", (summary.total_cases_closed / max(summary.total_cases_closed + summary.total_cases_pending, 1)) * 100),
            ("pending_cases_count", float(summary.total_cases_pending)),
        ]

        for kpi_code, value in kpi_mappings:
            await self._create_or_update_kpi_data(
                kpi_code=kpi_code,
                period_type=period_type,
                period_date=report_date,
                actual_value=value
            )

        for stat in by_judge:
            judge_kpi_mappings = [
                ("within_limit_closure_rate", stat.within_limit_closure_rate),
                ("average_closure_days", stat.average_closure_days),
                ("mediation_rate", stat.mediation_rate),
                ("appeal_rate", stat.appeal_rate),
                ("appeal_reversal_rate", stat.appeal_reversal_rate),
            ]
            for kpi_code, value in judge_kpi_mappings:
                await self._create_or_update_kpi_data(
                    kpi_code=kpi_code,
                    period_type=period_type,
                    period_date=report_date,
                    actual_value=value,
                    judge_id=stat.judge_id,
                    department_id=stat.department_id
                )

        for stat in by_department:
            dept_kpi_mappings = [
                ("within_limit_closure_rate", stat.within_limit_closure_rate),
                ("average_closure_days", stat.average_closure_days),
                ("mediation_rate", stat.mediation_rate),
            ]
            for kpi_code, value in dept_kpi_mappings:
                await self._create_or_update_kpi_data(
                    kpi_code=kpi_code,
                    period_type=period_type,
                    period_date=report_date,
                    actual_value=value,
                    department_id=stat.department_id
                )

    async def _create_or_update_kpi_data(
        self,
        kpi_code: str,
        period_type: str,
        period_date: datetime,
        actual_value: float,
        judge_id: Optional[int] = None,
        department_id: Optional[int] = None,
        case_type: Optional[str] = None,
        numerator: Optional[float] = None,
        denominator: Optional[float] = None
    ):
        kpi_stmt = select(KPI).where(KPI.kpi_code == kpi_code)
        kpi_result = await self.db.execute(kpi_stmt)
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
        existing_result = await self.db.execute(existing_stmt)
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
            existing.numerator = numerator
            existing.denominator = denominator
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
                numerator=numerator,
                denominator=denominator,
                calculated_at=datetime.utcnow()
            )
            self.db.add(kpi_data)

    async def get_report_list(
        self,
        skip: int = 0,
        limit: int = 50,
        report_type: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> Tuple[int, List[QualityReport]]:
        stmt = select(QualityReport)
        conditions = []

        if report_type:
            conditions.append(QualityReport.report_type == report_type)
        if start_date:
            conditions.append(QualityReport.report_date >= start_date)
        if end_date:
            conditions.append(QualityReport.report_date <= end_date)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(QualityReport.report_date.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def get_report_detail(self, report_id: int) -> Optional[QualityReport]:
        return await self.db.get(QualityReport, report_id)

    async def create_export_request(
        self,
        request: ReportExportRequest,
        user_id: int,
        report_id: Optional[int] = None
    ) -> ReportExport:
        export = ReportExport(
            user_id=user_id,
            report_id=report_id,
            export_type=request.export_type,
            export_format=request.export_format,
            parameters=request.model_dump(),
            status="pending"
        )
        self.db.add(export)
        await self.db.flush()
        return export

    async def update_export_status(
        self,
        export_id: int,
        status: str,
        file_path: Optional[str] = None,
        file_size: Optional[int] = None,
        error_message: Optional[str] = None
    ) -> Optional[ReportExport]:
        export = await self.db.get(ReportExport, export_id)
        if not export:
            return None

        export.status = status
        if status == "processing" and not export.started_at:
            export.started_at = datetime.utcnow()
        if status in ["completed", "failed"]:
            export.completed_at = datetime.utcnow()

        if file_path:
            export.file_path = file_path
        if file_size:
            export.file_size = file_size
        if error_message:
            export.error_message = error_message

        return export

    async def generate_excel_export(self, export_id: int) -> str:
        export = await self.db.get(ReportExport, export_id)
        if not export:
            raise ValueError(f"导出记录不存在: {export_id}")

        await self.update_export_status(export_id, "processing")

        try:
            params = ReportExportRequest(**export.parameters) if export.parameters else None
            file_path = await self._generate_multi_dimension_excel(params)

            file_size = os.path.getsize(file_path) if os.path.exists(file_path) else None
            await self.update_export_status(export_id, "completed", file_path=file_path, file_size=file_size)
            await self.db.commit()

            return file_path
        except Exception as e:
            logger.error(f"生成Excel导出失败: {str(e)}")
            await self.update_export_status(export_id, "failed", error_message=str(e))
            await self.db.commit()
            raise

    async def _generate_multi_dimension_excel(self, params: Optional[ReportExportRequest]) -> str:
        year = params.year if params else datetime.utcnow().year
        period_start = params.period_start if params else datetime(year, 1, 1)
        period_end = params.period_end if params else datetime(year, 12, 31, 23, 59, 59)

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

        summary = await self.calculate_summary(period_start, period_end)

        summary_sheet = workbook.add_worksheet('汇总概览')
        summary_sheet.set_column('A:B', 30)
        summary_sheet.set_column('C:C', 20)

        summary_sheet.merge_range('A1:C1', f'{year}年度审判质效汇总分析', title_format)

        summary_data = [
            ['指标名称', '指标值', '目标值'],
            ['新收案件数', summary.total_cases_filed, '-'],
            ['结案案件数', summary.total_cases_closed, '-'],
            ['未结案件数', summary.total_cases_pending, '-'],
            ['审限内结案率(%)', summary.within_limit_closure_rate, 95.0],
            ['平均审理天数', summary.average_closure_days, 60.0],
            ['调解率(%)', summary.mediation_rate, 35.0],
            ['上诉率(%)', summary.appeal_rate, 15.0],
            ['上诉改判率(%)', summary.appeal_reversal_rate, 5.0],
            ['执行完成率(%)', summary.execution_completion_rate, 85.0],
        ]

        for row_idx, row_data in enumerate(summary_data):
            for col_idx, value in enumerate(row_data):
                if row_idx == 0:
                    summary_sheet.write(row_idx + 1, col_idx, value, header_format)
                else:
                    fmt = percent_format if '%' in (str(row_data[0])) and col_idx > 0 else cell_format
                    if isinstance(value, (int, float)) and col_idx > 0:
                        summary_sheet.write(row_idx + 1, col_idx, value, fmt)
                    else:
                        summary_sheet.write(row_idx + 1, col_idx, value, cell_format)

        if params.include_judge:
            by_judge = await self.calculate_by_judge(period_start, period_end)
            judge_sheet = workbook.add_worksheet('法官维度')
            judge_sheet.set_column('A:I', 15)
            judge_sheet.set_column('B:B', 20)

            judge_headers = ['法官ID', '法官姓名', '所属庭室', '案件总数', '结案数', '未结案数',
                            '审限内结案率(%)', '平均审理天数', '调解率(%)']

            for col_idx, header in enumerate(judge_headers):
                judge_sheet.write(0, col_idx, header, header_format)

            for row_idx, stat in enumerate(by_judge, start=1):
                judge_sheet.write(row_idx, 0, stat.judge_id, cell_format)
                judge_sheet.write(row_idx, 1, stat.judge_name, cell_format)
                judge_sheet.write(row_idx, 2, stat.department_name, cell_format)
                judge_sheet.write(row_idx, 3, stat.total_cases, cell_format)
                judge_sheet.write(row_idx, 4, stat.closed_cases, cell_format)
                judge_sheet.write(row_idx, 5, stat.pending_cases, cell_format)
                judge_sheet.write(row_idx, 6, stat.within_limit_closure_rate, percent_format)
                judge_sheet.write(row_idx, 7, stat.average_closure_days, number_format)
                judge_sheet.write(row_idx, 8, stat.mediation_rate, percent_format)

        if params.include_case_type:
            by_case_type = await self.calculate_by_case_type(period_start, period_end)
            ct_sheet = workbook.add_worksheet('案由维度')
            ct_sheet.set_column('A:G', 18)

            ct_headers = ['案件类型', '类型名称', '案件总数', '结案数', '未结案数',
                         '审限内结案率(%)', '平均审理天数']

            for col_idx, header in enumerate(ct_headers):
                ct_sheet.write(0, col_idx, header, header_format)

            for row_idx, stat in enumerate(by_case_type, start=1):
                ct_sheet.write(row_idx, 0, stat.case_type, cell_format)
                ct_sheet.write(row_idx, 1, stat.case_type_name, cell_format)
                ct_sheet.write(row_idx, 2, stat.total_cases, cell_format)
                ct_sheet.write(row_idx, 3, stat.closed_cases, cell_format)
                ct_sheet.write(row_idx, 4, stat.pending_cases, cell_format)
                ct_sheet.write(row_idx, 5, stat.within_limit_closure_rate, percent_format)
                ct_sheet.write(row_idx, 6, stat.average_closure_days, number_format)

        if params.include_department:
            by_department = await self.calculate_by_department(period_start, period_end)
            dept_sheet = workbook.add_worksheet('庭室维度')
            dept_sheet.set_column('A:H', 18)

            dept_headers = ['庭室ID', '庭室名称', '法官人数', '案件总数', '结案数', '未结案数',
                           '审限内结案率(%)', '平均审理天数']

            for col_idx, header in enumerate(dept_headers):
                dept_sheet.write(0, col_idx, header, header_format)

            for row_idx, stat in enumerate(by_department, start=1):
                dept_sheet.write(row_idx, 0, stat.department_id, cell_format)
                dept_sheet.write(row_idx, 1, stat.department_name, cell_format)
                dept_sheet.write(row_idx, 2, stat.judge_count, cell_format)
                dept_sheet.write(row_idx, 3, stat.total_cases, cell_format)
                dept_sheet.write(row_idx, 4, stat.closed_cases, cell_format)
                dept_sheet.write(row_idx, 5, stat.pending_cases, cell_format)
                dept_sheet.write(row_idx, 6, stat.within_limit_closure_rate, percent_format)
                dept_sheet.write(row_idx, 7, stat.average_closure_days, number_format)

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

            month_summary = await self.calculate_summary(month_start, month_end)

            row_idx = month
            kpi_sheet.write(row_idx, 0, f'{year}-{month:02d}', cell_format)
            kpi_sheet.write(row_idx, 1, month_summary.total_cases_closed, cell_format)
            kpi_sheet.write(row_idx, 2, month_summary.within_limit_closure_rate, percent_format)
            kpi_sheet.write(row_idx, 3, month_summary.average_closure_days, number_format)
            kpi_sheet.write(row_idx, 4, month_summary.mediation_rate, percent_format)
            kpi_sheet.write(row_idx, 5, month_summary.appeal_rate, percent_format)
            kpi_sheet.write(row_idx, 6, month_summary.appeal_reversal_rate, percent_format)
            kpi_sheet.write(row_idx, 7, month_summary.total_cases_pending, cell_format)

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
        return file_path

    async def create_kpi(self, request: KPICreate) -> KPI:
        kpi = KPI(
            kpi_code=request.kpi_code,
            name=request.name,
            description=request.description,
            category=request.category.value if request.category else None,
            subcategory=request.subcategory,
            calculation_formula=request.calculation_formula,
            unit=request.unit,
            target_value=request.target_value,
            warning_threshold=request.warning_threshold,
            data_source=request.data_source,
            is_active=request.is_active
        )
        self.db.add(kpi)
        await self.db.flush()
        return kpi

    async def update_kpi(self, kpi_id: int, request: KPIUpdate) -> Optional[KPI]:
        kpi = await self.db.get(KPI, kpi_id)
        if not kpi:
            return None

        update_data = request.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            if key == 'category' and value:
                setattr(kpi, key, value.value)
            else:
                setattr(kpi, key, value)

        return kpi

    async def get_kpi_list(self, skip: int = 0, limit: int = 100, is_active: Optional[bool] = None) -> Tuple[int, List[KPI]]:
        stmt = select(KPI)
        if is_active is not None:
            stmt = stmt.where(KPI.is_active == is_active)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(KPI.category, KPI.kpi_code).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def initialize_default_kpis(self) -> int:
        existing_stmt = select(KPI.kpi_code)
        existing_result = await self.db.execute(existing_stmt)
        existing_codes = {row[0] for row in existing_result.all()}

        created_count = 0
        for kpi_def in DEFAULT_KPI_DEFINITIONS:
            if kpi_def["kpi_code"] not in existing_codes:
                kpi = KPI(
                    kpi_code=kpi_def["kpi_code"],
                    name=kpi_def["name"],
                    category=kpi_def["category"],
                    unit=kpi_def["unit"],
                    target_value=kpi_def["target_value"],
                    warning_threshold=kpi_def["warning_threshold"],
                    calculation_formula=kpi_def["calculation_formula"],
                    is_active=True
                )
                self.db.add(kpi)
                created_count += 1

        if created_count > 0:
            await self.db.flush()

        return created_count

    async def get_kpi_data(
        self,
        kpi_id: Optional[int] = None,
        kpi_code: Optional[str] = None,
        period_type: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        judge_id: Optional[int] = None,
        department_id: Optional[int] = None,
        case_type: Optional[str] = None,
        skip: int = 0,
        limit: int = 100
    ) -> Tuple[int, List[KPIData]]:
        stmt = select(KPIData).join(KPI, KPIData.kpi_id == KPI.id)
        conditions = []

        if kpi_id:
            conditions.append(KPIData.kpi_id == kpi_id)
        if kpi_code:
            conditions.append(KPI.kpi_code == kpi_code)
        if period_type:
            conditions.append(KPIData.period_type == period_type)
        if start_date:
            conditions.append(KPIData.period_date >= start_date)
        if end_date:
            conditions.append(KPIData.period_date <= end_date)
        if judge_id:
            conditions.append(KPIData.judge_id == judge_id)
        if department_id:
            conditions.append(KPIData.department_id == department_id)
        if case_type:
            conditions.append(KPIData.case_type == case_type)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(KPIData.period_date.desc(), KPIData.calculated_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def get_kpi_trend(
        self,
        kpi_code: str,
        period_type: str = "monthly",
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        judge_id: Optional[int] = None,
        department_id: Optional[int] = None
    ) -> Dict[str, Any]:
        kpi_stmt = select(KPI).where(KPI.kpi_code == kpi_code)
        kpi_result = await self.db.execute(kpi_stmt)
        kpi = kpi_result.scalar_one_or_none()

        if not kpi:
            raise ValueError(f"KPI不存在: {kpi_code}")

        end_date = end_date or datetime.utcnow()
        if period_type == "monthly":
            start_date = start_date or end_date - timedelta(days=365)
        elif period_type == "weekly":
            start_date = start_date or end_date - timedelta(days=84)
        else:
            start_date = start_date or end_date - timedelta(days=180)

        stmt = (
            select(KPIData)
            .where(
                and_(
                    KPIData.kpi_id == kpi.id,
                    KPIData.period_type == period_type,
                    KPIData.period_date >= start_date,
                    KPIData.period_date <= end_date,
                    KPIData.judge_id == judge_id if judge_id else True,
                    KPIData.department_id == department_id if department_id else True
                )
            )
            .order_by(KPIData.period_date)
        )
        result = await self.db.execute(stmt)
        data = result.scalars().all()

        return {
            "kpi_code": kpi_code,
            "kpi_name": kpi.name,
            "unit": kpi.unit,
            "target_value": kpi.target_value,
            "data": [
                {
                    "period": d.period_date.strftime("%Y-%m") if period_type == "monthly" else d.period_date.strftime("%Y-%m-%d"),
                    "value": d.actual_value
                }
                for d in data
            ]
        }

    async def get_export_list(
        self,
        user_id: Optional[int] = None,
        status: Optional[str] = None,
        skip: int = 0,
        limit: int = 50
    ) -> Tuple[int, List[ReportExport]]:
        stmt = select(ReportExport)
        conditions = []

        if user_id:
            conditions.append(ReportExport.user_id == user_id)
        if status:
            conditions.append(ReportExport.status == status)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(ReportExport.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def get_export_detail(self, export_id: int) -> Optional[ReportExport]:
        return await self.db.get(ReportExport, export_id)
