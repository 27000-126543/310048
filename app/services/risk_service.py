from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
from collections import defaultdict
import logging

from app.models.case import Case, CaseStatus, RiskAlert
from app.models.user import Judge, User, Department, JudgePerformance
from app.models.notification import Notification, NotificationType, NotificationChannel
from app.schemas.risk import (
    AlertType, AlertLevel, AlertStatus,
    CaseBacklogInfo, AppealReversalTrend, RiskScoreDetail,
    WeightAdjustmentSuggestion, JudgePerformanceStats,
    RiskAlertCreate, RiskAlertUpdate
)
from app.core.config import settings

logger = logging.getLogger(__name__)

BACKLOG_THRESHOLD_RATIO = 1.5
APPEAL_REVERSAL_RISING_THRESHOLD = 0.1
RISK_SCORE_WEIGHTS = {
    "workload": 0.25,
    "backlog": 0.30,
    "appeal": 0.25,
    "performance": 0.20
}


class RiskService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def calculate_case_backlog(self, judge_id: int) -> Tuple[int, int, float]:
        now = datetime.utcnow()
        thirty_days_ago = now - timedelta(days=30)

        pending_stmt = (
            select(func.count(Case.id))
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN])
                )
            )
        )
        pending_result = await self.db.execute(pending_stmt)
        pending_cases = pending_result.scalar() or 0

        closed_stmt = (
            select(func.count(Case.id))
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.status == CaseStatus.CLOSED,
                    Case.closed_date >= thirty_days_ago
                )
            )
        )
        closed_result = await self.db.execute(closed_stmt)
        closed_cases = closed_result.scalar() or 0

        backlog_ratio = pending_cases / closed_cases if closed_cases > 0 else float(pending_cases)

        return pending_cases, closed_cases, round(backlog_ratio, 2)

    async def calculate_department_avg_backlog(self, department_id: int) -> float:
        stmt = (
            select(Judge.id)
            .where(
                and_(
                    Judge.department_id == department_id,
                    Judge.is_active == True
                )
            )
        )
        result = await self.db.execute(stmt)
        judge_ids = result.scalars().all()

        if not judge_ids:
            return 0.0

        total_backlog = 0.0
        valid_judges = 0

        for jid in judge_ids:
            _, _, ratio = await self.calculate_case_backlog(jid)
            if ratio > 0:
                total_backlog += ratio
                valid_judges += 1

        return round(total_backlog / max(valid_judges, 1), 2)

    async def get_judge_backlog_info(
        self,
        judge_id: int,
        threshold_ratio: float = BACKLOG_THRESHOLD_RATIO
    ) -> Optional[CaseBacklogInfo]:
        judge = await self.db.get(Judge, judge_id)
        if not judge or not judge.is_active:
            return None

        user = await self.db.get(User, judge.user_id)
        department = await self.db.get(Department, judge.department_id)

        pending_cases, closed_cases, backlog_ratio = await self.calculate_case_backlog(judge_id)
        dept_avg = await self.calculate_department_avg_backlog(judge.department_id)

        ratio_to_average = backlog_ratio / dept_avg if dept_avg > 0 else 0
        is_over_threshold = ratio_to_average >= threshold_ratio

        return CaseBacklogInfo(
            judge_id=judge_id,
            judge_name=user.full_name if user else "",
            department_id=judge.department_id,
            department_name=department.name if department else "",
            pending_cases=pending_cases,
            closed_cases_month=closed_cases,
            backlog_ratio=backlog_ratio,
            department_avg_backlog=dept_avg,
            ratio_to_average=round(ratio_to_average, 2),
            is_over_threshold=is_over_threshold,
            threshold=threshold_ratio
        )

    async def get_all_backlog_info(
        self,
        department_id: Optional[int] = None,
        threshold_ratio: float = BACKLOG_THRESHOLD_RATIO
    ) -> List[CaseBacklogInfo]:
        stmt = select(Judge).where(Judge.is_active == True)
        if department_id:
            stmt = stmt.where(Judge.department_id == department_id)

        result = await self.db.execute(stmt)
        judges = result.scalars().all()

        backlog_list = []
        for judge in judges:
            info = await self.get_judge_backlog_info(judge.id, threshold_ratio)
            if info:
                backlog_list.append(info)

        return sorted(backlog_list, key=lambda x: x.ratio_to_average, reverse=True)

    async def check_backlog_and_create_alert(
        self,
        judge_id: int,
        threshold_ratio: float = BACKLOG_THRESHOLD_RATIO
    ) -> Optional[RiskAlert]:
        backlog_info = await self.get_judge_backlog_info(judge_id, threshold_ratio)
        if not backlog_info or not backlog_info.is_over_threshold:
            return None

        existing_stmt = (
            select(RiskAlert)
            .where(
                and_(
                    RiskAlert.judge_id == judge_id,
                    RiskAlert.alert_type == AlertType.BACKLOG_EXCEEDED,
                    RiskAlert.is_resolved == False
                )
            )
        )
        existing_result = await self.db.execute(existing_stmt)
        existing_alert = existing_result.scalar_one_or_none()

        if existing_alert:
            return None

        alert = RiskAlert(
            alert_type=AlertType.BACKLOG_EXCEEDED,
            alert_level=AlertLevel.HIGH,
            judge_id=judge_id,
            department_id=backlog_info.department_id,
            title=f"案件积压率超标预警：{backlog_info.judge_name}",
            message=(
                f"法官{backlog_info.judge_name}当前案件积压率为{backlog_info.ratio_to_average * 100:.1f}%，"
                f"超过同庭平均水平的{threshold_ratio * 100:.0f}%阈值。"
                f"待办案件：{backlog_info.pending_cases}件，"
                f"近30天结案：{backlog_info.closed_cases_month}件，"
                f"同庭平均积压率：{backlog_info.department_avg_backlog:.2f}"
            ),
            data={
                "pending_cases": backlog_info.pending_cases,
                "closed_cases_month": backlog_info.closed_cases_month,
                "backlog_ratio": backlog_info.backlog_ratio,
                "department_avg_backlog": backlog_info.department_avg_backlog,
                "ratio_to_average": backlog_info.ratio_to_average
            },
            threshold_value=threshold_ratio,
            actual_value=backlog_info.ratio_to_average,
            suggestions=[
                "建议减少新案件分配量",
                "考虑案件分流至其他法官",
                "安排法官助理协助处理",
                "评估是否需要调整分配权重"
            ]
        )

        self.db.add(alert)
        await self.db.flush()

        await self._send_alert_notification(alert, backlog_info.judge_name)

        return alert

    async def get_appeal_reversal_rate(self, judge_id: int, start_date: datetime, end_date: datetime) -> Tuple[int, int, float]:
        closed_stmt = (
            select(func.count(Case.id))
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.status == CaseStatus.CLOSED,
                    Case.closed_date >= start_date,
                    Case.closed_date <= end_date,
                    Case.is_appealed == True
                )
            )
        )
        closed_result = await self.db.execute(closed_stmt)
        appeal_count = closed_result.scalar() or 0

        reversal_stmt = (
            select(func.count(Case.id))
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.status == CaseStatus.CLOSED,
                    Case.closed_date >= start_date,
                    Case.closed_date <= end_date,
                    Case.is_appealed == True,
                    Case.appeal_result == "reversed"
                )
            )
        )
        reversal_result = await self.db.execute(reversal_stmt)
        reversal_count = reversal_result.scalar() or 0

        rate = reversal_count / appeal_count if appeal_count > 0 else 0.0
        return appeal_count, reversal_count, round(rate, 4)

    async def get_appeal_reversal_trend(self, judge_id: int, months: int = 6) -> Optional[AppealReversalTrend]:
        judge = await self.db.get(Judge, judge_id)
        if not judge or not judge.is_active:
            return None

        user = await self.db.get(User, judge.user_id)

        now = datetime.utcnow()
        monthly_data = []
        rates = []

        for i in range(months - 1, -1, -1):
            month_start = datetime(now.year, now.month - i, 1) if now.month - i > 0 else \
                datetime(now.year - 1, 12 - i + 1, 1)

            if month_start.month == 12:
                next_month = datetime(month_start.year + 1, 1, 1)
            else:
                next_month = datetime(month_start.year, month_start.month + 1, 1)

            month_end = next_month - timedelta(seconds=1)

            appeal_count, reversal_count, rate = await self.get_appeal_reversal_rate(
                judge_id, month_start, month_end
            )

            rates.append(rate)
            monthly_data.append({
                "month": month_start.strftime("%Y-%m"),
                "appeal_count": appeal_count,
                "reversal_count": reversal_count,
                "reversal_rate": rate
            })

        if len(rates) < 2:
            return AppealReversalTrend(
                judge_id=judge_id,
                judge_name=user.full_name if user else "",
                monthly_data=monthly_data,
                is_rising=False,
                consecutive_months=0,
                current_rate=rates[-1] if rates else 0,
                previous_rate=0,
                change_percentage=0
            )

        current_rate = rates[-1]
        previous_rate = rates[-2]

        consecutive_months = 0
        for i in range(len(rates) - 1, 0, -1):
            if rates[i] > rates[i - 1] and (rates[i] - rates[i - 1]) >= APPEAL_REVERSAL_RISING_THRESHOLD:
                consecutive_months += 1
            else:
                break

        is_rising = consecutive_months >= 2
        change_percentage = ((current_rate - previous_rate) / previous_rate * 100) if previous_rate > 0 else 0

        return AppealReversalTrend(
            judge_id=judge_id,
            judge_name=user.full_name if user else "",
            monthly_data=monthly_data,
            is_rising=is_rising,
            consecutive_months=consecutive_months,
            current_rate=current_rate,
            previous_rate=previous_rate,
            change_percentage=round(change_percentage, 2)
        )

    async def check_appeal_reversal_and_create_alert(self, judge_id: int) -> Optional[RiskAlert]:
        trend = await self.get_appeal_reversal_trend(judge_id)
        if not trend or not trend.is_rising:
            return None

        existing_stmt = (
            select(RiskAlert)
            .where(
                and_(
                    RiskAlert.judge_id == judge_id,
                    RiskAlert.alert_type == AlertType.APPEAL_REVERSAL_RISING,
                    RiskAlert.is_resolved == False
                )
            )
        )
        existing_result = await self.db.execute(existing_stmt)
        existing_alert = existing_result.scalar_one_or_none()

        if existing_alert:
            return None

        alert = RiskAlert(
            alert_type=AlertType.APPEAL_REVERSAL_RISING,
            alert_level=AlertLevel.MEDIUM,
            judge_id=judge_id,
            title=f"上诉改判率连续上升预警：{trend.judge_name}",
            message=(
                f"法官{trend.judge_name}上诉改判率已连续{trend.consecutive_months}个月上升。"
                f"当前改判率：{trend.current_rate * 100:.2f}%，"
                f"上月改判率：{trend.previous_rate * 100:.2f}%，"
                f"变动幅度：{trend.change_percentage:+.2f}%"
            ),
            data={
                "monthly_data": trend.monthly_data,
                "consecutive_months": trend.consecutive_months,
                "current_rate": trend.current_rate,
                "previous_rate": trend.previous_rate,
                "change_percentage": trend.change_percentage
            },
            threshold_value=APPEAL_REVERSAL_RISING_THRESHOLD,
            actual_value=trend.current_rate,
            suggestions=[
                "建议组织案件质量评查",
                "安排资深法官进行业务指导",
                "开展改判案件专题分析会",
                "考虑调整法官分配权重"
            ]
        )

        self.db.add(alert)
        await self.db.flush()

        await self._send_alert_notification(alert, trend.judge_name)

        return alert

    async def calculate_risk_score(self, judge_id: int) -> Optional[RiskScoreDetail]:
        judge = await self.db.get(Judge, judge_id)
        if not judge or not judge.is_active:
            return None

        factors = []

        load_ratio = judge.current_load / max(judge.max_load, 1)
        if load_ratio >= 0.9:
            workload_score = 90.0
            factors.append("当前负荷接近饱和")
        elif load_ratio >= 0.7:
            workload_score = 70.0
            factors.append("当前负荷较高")
        elif load_ratio >= 0.5:
            workload_score = 50.0
            factors.append("当前负荷适中")
        else:
            workload_score = 20.0
            factors.append("当前负荷较低")

        _, _, backlog_ratio = await self.calculate_case_backlog(judge_id)
        dept_avg = await self.calculate_department_avg_backlog(judge.department_id)
        ratio_to_average = backlog_ratio / dept_avg if dept_avg > 0 else 0

        if ratio_to_average >= 1.5:
            backlog_score = 95.0
            factors.append("积压率远超同庭平均")
        elif ratio_to_average >= 1.2:
            backlog_score = 75.0
            factors.append("积压率高于同庭平均")
        elif ratio_to_average >= 0.8:
            backlog_score = 45.0
            factors.append("积压率接近同庭平均")
        else:
            backlog_score = 20.0
            factors.append("积压率低于同庭平均")

        trend = await self.get_appeal_reversal_trend(judge_id)
        if trend and trend.is_rising:
            appeal_score = 85.0
            factors.append("上诉改判率连续上升")
        elif trend and trend.current_rate >= 0.2:
            appeal_score = 70.0
            factors.append("上诉改判率偏高")
        elif trend and trend.current_rate >= 0.1:
            appeal_score = 45.0
            factors.append("上诉改判率正常")
        else:
            appeal_score = 20.0
            factors.append("上诉改判率良好")

        if judge.performance_score <= 60:
            performance_score = 90.0
            factors.append("绩效评分偏低")
        elif judge.performance_score <= 75:
            performance_score = 65.0
            factors.append("绩效评分中等")
        elif judge.performance_score <= 85:
            performance_score = 40.0
            factors.append("绩效评分良好")
        else:
            performance_score = 15.0
            factors.append("绩效评分优秀")

        total_score = (
            workload_score * RISK_SCORE_WEIGHTS["workload"] +
            backlog_score * RISK_SCORE_WEIGHTS["backlog"] +
            appeal_score * RISK_SCORE_WEIGHTS["appeal"] +
            performance_score * RISK_SCORE_WEIGHTS["performance"]
        )

        total_score = round(total_score, 2)

        if total_score >= 75:
            risk_level = "high"
        elif total_score >= 50:
            risk_level = "medium"
        elif total_score >= 25:
            risk_level = "low"
        else:
            risk_level = "normal"

        return RiskScoreDetail(
            workload_score=workload_score,
            backlog_score=backlog_score,
            appeal_score=appeal_score,
            performance_score=performance_score,
            total_score=total_score,
            risk_level=risk_level,
            factors=factors
        )

    async def suggest_weight_adjustment(self, judge_id: int, auto_apply: bool = False) -> Optional[WeightAdjustmentSuggestion]:
        judge = await self.db.get(Judge, judge_id)
        if not judge or not judge.is_active:
            return None

        user = await self.db.get(User, judge.user_id)
        risk_score = await self.calculate_risk_score(judge_id)
        backlog_info = await self.get_judge_backlog_info(judge_id)
        trend = await self.get_appeal_reversal_trend(judge_id)

        if not risk_score or not backlog_info:
            return None

        reasons = []
        adjustment_type = "maintain"
        weight_change = 0.0

        if backlog_info.ratio_to_average >= 2.0:
            weight_change = -0.4
            adjustment_type = "significant_reduction"
            reasons.append(f"积压率达到同庭平均的{backlog_info.ratio_to_average * 100:.0f}%，需大幅减少分配")
        elif backlog_info.ratio_to_average >= 1.5:
            weight_change = -0.2
            adjustment_type = "moderate_reduction"
            reasons.append(f"积压率超过阈值，建议减少分配")
        elif backlog_info.ratio_to_average <= 0.5:
            weight_change = 0.2
            adjustment_type = "moderate_increase"
            reasons.append("积压率较低，可适当增加分配")

        if trend and trend.is_rising:
            weight_change -= 0.1
            reasons.append("上诉改判率连续上升，适当减少分配")

        if judge.performance_score >= 90:
            weight_change += 0.1
            reasons.append("绩效表现优秀，可适当增加分配")
        elif judge.performance_score <= 60:
            weight_change -= 0.1
            reasons.append("绩效表现待提升，适当减少分配")

        suggested_weight = round(max(0.3, min(2.0, judge.allocation_weight + weight_change)), 2)
        confidence_score = 0.0

        if abs(weight_change) >= 0.3:
            confidence_score = 0.9
        elif abs(weight_change) >= 0.1:
            confidence_score = 0.7
        else:
            confidence_score = 0.5

        impact_analysis = {
            "current_weight": judge.allocation_weight,
            "suggested_weight": suggested_weight,
            "weight_change": suggested_weight - judge.allocation_weight,
            "expected_load_change": f"{((suggested_weight / judge.allocation_weight) - 1) * 100:+.1f}%" if judge.allocation_weight > 0 else "N/A",
            "risk_score": risk_score.total_score,
            "risk_level": risk_score.risk_level
        }

        suggested_actions = []
        if weight_change < 0:
            suggested_actions.append("减少该法官的新案件分配量")
            suggested_actions.append("考虑将部分案件分流至其他法官")
            if backlog_info.pending_cases > 10:
                suggested_actions.append("安排法官助理协助清理积压案件")
        elif weight_change > 0:
            suggested_actions.append("可适当增加该法官的案件分配")
            suggested_actions.append("考虑分配一些复杂案件以充分利用其能力")
        else:
            suggested_actions.append("维持当前分配权重不变")
            suggested_actions.append("持续监控法官工作状态")

        if auto_apply and suggested_weight != judge.allocation_weight:
            judge.allocation_weight = suggested_weight
            await self.db.flush()

            alert = RiskAlert(
                alert_type=AlertType.WEIGHT_ADJUSTMENT,
                alert_level=AlertLevel.LOW,
                judge_id=judge_id,
                title=f"分配权重已自动调整：{user.full_name if user else ''}",
                message=(
                    f"法官{user.full_name if user else ''}的分配权重已从{judge.allocation_weight - weight_change}调整为{suggested_weight}。"
                    f"调整原因：{'；'.join(reasons)}"
                ),
                data={
                    "old_weight": judge.allocation_weight - weight_change,
                    "new_weight": suggested_weight,
                    "reasons": reasons
                },
                suggestions=suggested_actions
            )
            self.db.add(alert)

        return WeightAdjustmentSuggestion(
            judge_id=judge_id,
            judge_name=user.full_name if user else "",
            current_weight=judge.allocation_weight,
            suggested_weight=suggested_weight,
            adjustment_reason="；".join(reasons) if reasons else "当前状态正常，无需调整",
            adjustment_type=adjustment_type,
            confidence_score=confidence_score,
            impact_analysis=impact_analysis,
            suggested_actions=suggested_actions
        )

    async def update_judge_performance(self, judge_id: int, period_type: str = "monthly") -> Optional[JudgePerformance]:
        judge = await self.db.get(Judge, judge_id)
        if not judge or not judge.is_active:
            return None

        now = datetime.utcnow()

        if period_type == "weekly":
            period_start = now - timedelta(days=7)
        elif period_type == "quarterly":
            period_start = now - timedelta(days=90)
        elif period_type == "yearly":
            period_start = now - timedelta(days=365)
        else:
            period_start = datetime(now.year, now.month, 1)

        period_end = now

        pending_cases, closed_cases, backlog_ratio = await self.calculate_case_backlog(judge_id)
        dept_avg = await self.calculate_department_avg_backlog(judge.department_id)

        appeal_stmt = (
            select(Case)
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.status == CaseStatus.CLOSED,
                    Case.closed_date >= period_start,
                    Case.closed_date <= period_end,
                    Case.is_appealed == True
                )
            )
        )
        appeal_result = await self.db.execute(appeal_stmt)
        appealed_cases = appeal_result.scalars().all()
        appeal_count = len(appealed_cases)
        appeal_reversal_count = sum(1 for c in appealed_cases if c.appeal_result == "reversed")
        appeal_reversal_rate = appeal_reversal_count / appeal_count if appeal_count > 0 else 0.0

        all_closed_stmt = (
            select(Case)
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.status == CaseStatus.CLOSED,
                    Case.closed_date >= period_start,
                    Case.closed_date <= period_end
                )
            )
        )
        all_closed_result = await self.db.execute(all_closed_stmt)
        all_closed_cases = all_closed_result.scalars().all()
        total_closed = len(all_closed_cases)

        closure_rate = total_closed / max(total_closed + pending_cases, 1)
        within_limit_count = sum(1 for c in all_closed_cases if c.actual_days and c.estimated_days and c.actual_days <= c.estimated_days)
        within_limit_rate = within_limit_count / max(total_closed, 1)

        mediation_count = sum(1 for c in all_closed_cases if c.extra_data and c.extra_data.get("mediation_success"))
        mediation_rate = mediation_count / max(total_closed, 1)

        avg_days = sum(c.actual_days or 0 for c in all_closed_cases) / max(total_closed, 1)

        total_stmt = (
            select(func.count(Case.id))
            .where(
                and_(
                    Case.judge_id == judge_id,
                    Case.filing_date >= period_start,
                    Case.filing_date <= period_end
                )
            )
        )
        total_result = await self.db.execute(total_stmt)
        total_cases = total_result.scalar() or 0

        performance_score = (
            closure_rate * 25 +
            within_limit_rate * 25 +
            (1 - appeal_reversal_rate) * 25 +
            mediation_rate * 15 +
            max(0, (90 - avg_days) / 90) * 10
        )

        performance = JudgePerformance(
            judge_id=judge_id,
            period_type=period_type,
            period_start=period_start,
            period_end=period_end,
            total_cases=total_cases,
            closed_cases=total_closed,
            closure_rate=round(closure_rate, 4),
            within_limit_rate=round(within_limit_rate, 4),
            mediation_rate=round(mediation_rate, 4),
            average_days=round(avg_days, 2),
            appeal_count=appeal_count,
            appeal_reversal_count=appeal_reversal_count,
            appeal_reversal_rate=round(appeal_reversal_rate, 4),
            case_backlog=pending_cases,
            backlog_ratio=round(backlog_ratio, 4),
            department_avg_backlog=round(dept_avg, 4)
        )

        self.db.add(performance)
        await self.db.flush()

        judge.performance_score = round(performance_score, 2)
        judge.appeal_reversal_rate = round(appeal_reversal_rate, 4)
        judge.mediation_rate = round(mediation_rate, 4)
        judge.average_closure_days = round(avg_days, 2)
        judge.current_load = pending_cases

        return performance

    async def get_performance_stats(
        self,
        judge_id: Optional[int] = None,
        department_id: Optional[int] = None,
        period_type: str = "monthly",
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> List[JudgePerformanceStats]:
        stmt = select(JudgePerformance)

        if judge_id:
            stmt = stmt.where(JudgePerformance.judge_id == judge_id)
        if start_date:
            stmt = stmt.where(JudgePerformance.period_start >= start_date)
        if end_date:
            stmt = stmt.where(JudgePerformance.period_end <= end_date)
        if period_type:
            stmt = stmt.where(JudgePerformance.period_type == period_type)

        if department_id:
            stmt = stmt.join(Judge, Judge.id == JudgePerformance.judge_id)
            stmt = stmt.where(Judge.department_id == department_id)

        stmt = stmt.order_by(JudgePerformance.period_start.desc())
        result = await self.db.execute(stmt)
        performances = result.scalars().all()

        dept_avg_stmt = (
            select(
                JudgePerformance.period_start,
                func.avg(JudgePerformance.performance_score).label("avg_score")
            )
            .select_from(JudgePerformance)
            .join(Judge, Judge.id == JudgePerformance.judge_id)
            .group_by(JudgePerformance.period_start)
        )
        dept_avg_result = await self.db.execute(dept_avg_stmt)
        dept_avg_map = {row[0]: row[1] for row in dept_avg_result.all()}

        all_judge_scores = defaultdict(list)
        for perf in performances:
            all_judge_scores[perf.period_start].append((perf.judge_id, perf.performance_score))

        rankings = {}
        for period_start, scores in all_judge_scores.items():
            sorted_scores = sorted(scores, key=lambda x: x[1], reverse=True)
            for rank, (jid, score) in enumerate(sorted_scores, 1):
                rankings[(period_start, jid)] = rank

        stats_list = []
        for perf in performances:
            judge = await self.db.get(Judge, perf.judge_id)
            if not judge:
                continue

            user = await self.db.get(User, judge.user_id)
            department = await self.db.get(Department, judge.department_id)

            stats = JudgePerformanceStats(
                judge_id=perf.judge_id,
                judge_name=user.full_name if user else "",
                department_id=judge.department_id,
                department_name=department.name if department else "",
                period_type=perf.period_type,
                period_start=perf.period_start,
                period_end=perf.period_end,
                total_cases=perf.total_cases,
                closed_cases=perf.closed_cases,
                closure_rate=perf.closure_rate,
                within_limit_rate=perf.within_limit_rate,
                mediation_rate=perf.mediation_rate,
                average_days=perf.average_days,
                appeal_count=perf.appeal_count,
                appeal_reversal_count=perf.appeal_reversal_count,
                appeal_reversal_rate=perf.appeal_reversal_rate,
                case_backlog=perf.case_backlog,
                backlog_ratio=perf.backlog_ratio,
                department_avg_backlog=perf.department_avg_backlog,
                performance_score=perf.performance_score,
                performance_ranking=rankings.get((perf.period_start, perf.judge_id))
            )
            stats_list.append(stats)

        return stats_list

    async def get_alert_list(
        self,
        skip: int = 0,
        limit: int = 50,
        alert_type: Optional[AlertType] = None,
        alert_level: Optional[AlertLevel] = None,
        is_resolved: Optional[bool] = None,
        judge_id: Optional[int] = None,
        department_id: Optional[int] = None
    ) -> Tuple[int, List[RiskAlert]]:
        stmt = select(RiskAlert)
        conditions = []

        if alert_type:
            conditions.append(RiskAlert.alert_type == alert_type)
        if alert_level:
            conditions.append(RiskAlert.alert_level == alert_level)
        if is_resolved is not None:
            conditions.append(RiskAlert.is_resolved == is_resolved)
        if judge_id:
            conditions.append(RiskAlert.judge_id == judge_id)
        if department_id:
            conditions.append(RiskAlert.department_id == department_id)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(RiskAlert.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def get_alert_detail(self, alert_id: int) -> Optional[RiskAlert]:
        return await self.db.get(RiskAlert, alert_id)

    async def process_alert(
        self,
        alert_id: int,
        status: AlertStatus,
        processed_by: int,
        resolution_notes: Optional[str] = None
    ) -> Optional[RiskAlert]:
        alert = await self.db.get(RiskAlert, alert_id)
        if not alert:
            return None

        alert.is_resolved = status in [AlertStatus.RESOLVED, AlertStatus.DISMISSED]
        alert.resolved_at = datetime.utcnow() if alert.is_resolved else None
        alert.resolved_by = processed_by if alert.is_resolved else None
        alert.resolution_notes = resolution_notes

        return alert

    async def create_alert(self, alert_data: RiskAlertCreate, created_by: int) -> RiskAlert:
        alert = RiskAlert(
            alert_type=alert_data.alert_type,
            alert_level=alert_data.alert_level,
            case_id=alert_data.case_id,
            judge_id=alert_data.judge_id,
            department_id=alert_data.department_id,
            title=alert_data.title,
            message=alert_data.message,
            data=alert_data.data,
            threshold_value=alert_data.threshold_value,
            actual_value=alert_data.actual_value,
            suggestions=alert_data.suggestions
        )

        self.db.add(alert)
        await self.db.flush()

        judge_name = ""
        if alert_data.judge_id:
            judge = await self.db.get(Judge, alert_data.judge_id)
            if judge:
                user = await self.db.get(User, judge.user_id)
                judge_name = user.full_name if user else ""

        await self._send_alert_notification(alert, judge_name)

        return alert

    async def _send_alert_notification(self, alert: RiskAlert, judge_name: str = ""):
        try:
            recipient_ids = []

            if alert.judge_id:
                judge = await self.db.get(Judge, alert.judge_id)
                if judge and judge.user_id:
                    recipient_ids.append(judge.user_id)

            dept_admin_stmt = (
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    and_(
                        Role.name.in_(["admin", "department_head", "court_leader"]),
                        User.is_active == True
                    )
                )
            )
            dept_admin_result = await self.db.execute(dept_admin_stmt)
            admin_ids = dept_admin_result.scalars().all()
            recipient_ids.extend(admin_ids)

            recipient_ids = list(set(recipient_ids))

            for user_id in recipient_ids:
                notification = Notification(
                    user_id=user_id,
                    notification_type=NotificationType.SYSTEM,
                    title=alert.title,
                    message=alert.message,
                    channels=[NotificationChannel.IN_APP],
                    priority=alert.alert_level,
                    scheduled_at=datetime.utcnow(),
                    metadata={
                        "alert_id": alert.id,
                        "alert_type": alert.alert_type,
                        "alert_level": alert.alert_level
                    }
                )
                self.db.add(notification)

            await self.db.flush()
            logger.info(f"风险预警通知已发送: alert_id={alert.id}, recipients={len(recipient_ids)}")
        except Exception as e:
            logger.error(f"发送风险预警通知失败: alert_id={alert.id}, error={str(e)}")

    async def monitor_judge_workload(self) -> Dict[str, Any]:
        stmt = select(Judge).where(Judge.is_active == True)
        result = await self.db.execute(stmt)
        judges = result.scalars().all()

        alerts_created = 0
        overload_count = 0

        for judge in judges:
            load_ratio = judge.current_load / max(judge.max_load, 1)

            if load_ratio >= 0.9:
                overload_count += 1

                existing_stmt = (
                    select(RiskAlert)
                    .where(
                        and_(
                            RiskAlert.judge_id == judge.id,
                            RiskAlert.alert_type == AlertType.WORKLOAD_OVERLOAD,
                            RiskAlert.is_resolved == False
                        )
                    )
                )
                existing_result = await self.db.execute(existing_stmt)
                existing_alert = existing_result.scalar_one_or_none()

                if not existing_alert:
                    user = await self.db.get(User, judge.user_id)
                    alert = RiskAlert(
                        alert_type=AlertType.WORKLOAD_OVERLOAD,
                        alert_level=AlertLevel.CRITICAL if load_ratio >= 1.0 else AlertLevel.HIGH,
                        judge_id=judge.id,
                        department_id=judge.department_id,
                        title=f"法官工作量饱和预警：{user.full_name if user else ''}",
                        message=(
                            f"法官{user.full_name if user else ''}当前工作负荷达到{load_ratio * 100:.1f}%，"
                            f"当前在办案件{judge.current_load}件，最大负荷{judge.max_load}件。"
                        ),
                        data={
                            "current_load": judge.current_load,
                            "max_load": judge.max_load,
                            "load_ratio": load_ratio
                        },
                        threshold_value=0.9,
                        actual_value=load_ratio,
                        suggestions=[
                            "立即暂停新案件分配",
                            "紧急调配案件至其他法官",
                            "考虑安排加班或增派助理"
                        ]
                    )
                    self.db.add(alert)
                    alerts_created += 1

        await self.db.commit()

        return {
            "monitored_judges": len(judges),
            "overload_count": overload_count,
            "alerts_created": alerts_created
        }

    async def generate_risk_alerts(self) -> Dict[str, Any]:
        stmt = select(Judge).where(Judge.is_active == True)
        result = await self.db.execute(stmt)
        judges = result.scalars().all()

        backlog_alerts = 0
        appeal_alerts = 0

        for judge in judges:
            backlog_alert = await self.check_backlog_and_create_alert(judge.id)
            if backlog_alert:
                backlog_alerts += 1

            appeal_alert = await self.check_appeal_reversal_and_create_alert(judge.id)
            if appeal_alert:
                appeal_alerts += 1

        await self.db.commit()

        return {
            "monitored_judges": len(judges),
            "backlog_alerts": backlog_alerts,
            "appeal_alerts": appeal_alerts,
            "total_alerts": backlog_alerts + appeal_alerts
        }
