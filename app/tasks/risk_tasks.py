from datetime import datetime, timedelta
from typing import List, Dict, Any
from collections import defaultdict
import logging

from celery import Task
from sqlalchemy import and_, func, select

from app.tasks.celery_app import celery_app
from app.core.database import get_sync_db
from app.models.case import Case, CaseStatus, RiskAlert
from app.models.user import User, Judge, JudgePerformance, Department
from app.models.notification import Notification, NotificationType, NotificationChannel
from app.schemas.risk import AlertType, AlertLevel

logger = logging.getLogger(__name__)

BACKLOG_THRESHOLD_RATIO = 1.5
APPEAL_REVERSAL_RISING_THRESHOLD = 0.1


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


def _calculate_case_backlog_sync(db, judge_id: int) -> tuple:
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
    pending_result = db.execute(pending_stmt)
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
    closed_result = db.execute(closed_stmt)
    closed_cases = closed_result.scalar() or 0

    backlog_ratio = pending_cases / closed_cases if closed_cases > 0 else float(pending_cases)

    return pending_cases, closed_cases, round(backlog_ratio, 2)


def _calculate_department_avg_backlog_sync(db, department_id: int) -> float:
    stmt = (
        select(Judge.id)
        .where(
            and_(
                Judge.department_id == department_id,
                Judge.is_active == True
            )
        )
    )
    result = db.execute(stmt)
    judge_ids = result.scalars().all()

    if not judge_ids:
        return 0.0

    total_backlog = 0.0
    valid_judges = 0

    for jid in judge_ids:
        _, _, ratio = _calculate_case_backlog_sync(db, jid)
        if ratio > 0:
            total_backlog += ratio
            valid_judges += 1

    return round(total_backlog / max(valid_judges, 1), 2)


def _send_alert_notification_sync(db, alert: RiskAlert, judge_name: str = ""):
    try:
        recipient_ids = []

        if alert.judge_id:
            judge = db.get(Judge, alert.judge_id)
            if judge and judge.user_id:
                recipient_ids.append(judge.user_id)

        from app.models.user import Role, UserRole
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
        dept_admin_result = db.execute(dept_admin_stmt)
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
            db.add(notification)

        db.flush()
        logger.info(f"风险预警通知已发送: alert_id={alert.id}, recipients={len(recipient_ids)}")
    except Exception as e:
        logger.error(f"发送风险预警通知失败: alert_id={alert.id}, error={str(e)}")


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.risk_tasks.monitor_judge_workload")
def monitor_judge_workload(self):
    db = self.db

    stmt = select(Judge).where(Judge.is_active == True)
    result = db.execute(stmt)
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
            existing_result = db.execute(existing_stmt)
            existing_alert = existing_result.scalar_one_or_none()

            if not existing_alert:
                user = db.get(User, judge.user_id)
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
                db.add(alert)
                db.flush()
                _send_alert_notification_sync(db, alert, user.full_name if user else "")
                alerts_created += 1

    db.commit()

    return {
        "monitored_judges": len(judges),
        "overload_count": overload_count,
        "alerts_created": alerts_created
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.risk_tasks.monitor_appeal_reversal_rate")
def monitor_appeal_reversal_rate(self):
    db = self.db

    stmt = select(Judge).where(Judge.is_active == True)
    result = db.execute(stmt)
    judges = result.scalars().all()

    alerts_created = 0
    rising_count = 0

    for judge in judges:
        now = datetime.utcnow()
        monthly_data = []
        rates = []

        for i in range(5, -1, -1):
            month_start = datetime(now.year, now.month - i, 1) if now.month - i > 0 else \
                datetime(now.year - 1, 12 - i + 1, 1)

            if month_start.month == 12:
                next_month = datetime(month_start.year + 1, 1, 1)
            else:
                next_month = datetime(month_start.year, month_start.month + 1, 1)

            month_end = next_month - timedelta(seconds=1)

            appeal_stmt = (
                select(func.count(Case.id))
                .where(
                    and_(
                        Case.judge_id == judge.id,
                        Case.status == CaseStatus.CLOSED,
                        Case.closed_date >= month_start,
                        Case.closed_date <= month_end,
                        Case.is_appealed == True
                    )
                )
            )
            appeal_result = db.execute(appeal_stmt)
            appeal_count = appeal_result.scalar() or 0

            reversal_stmt = (
                select(func.count(Case.id))
                .where(
                    and_(
                        Case.judge_id == judge.id,
                        Case.status == CaseStatus.CLOSED,
                        Case.closed_date >= month_start,
                        Case.closed_date <= month_end,
                        Case.is_appealed == True,
                        Case.appeal_result == "reversed"
                    )
                )
            )
            reversal_result = db.execute(reversal_stmt)
            reversal_count = reversal_result.scalar() or 0

            rate = reversal_count / appeal_count if appeal_count > 0 else 0.0
            rates.append(round(rate, 4))
            monthly_data.append({
                "month": month_start.strftime("%Y-%m"),
                "appeal_count": appeal_count,
                "reversal_count": reversal_count,
                "reversal_rate": round(rate, 4)
            })

        if len(rates) < 2:
            continue

        current_rate = rates[-1]
        previous_rate = rates[-2]

        consecutive_months = 0
        for i in range(len(rates) - 1, 0, -1):
            if rates[i] > rates[i - 1] and (rates[i] - rates[i - 1]) >= APPEAL_REVERSAL_RISING_THRESHOLD:
                consecutive_months += 1
            else:
                break

        is_rising = consecutive_months >= 2

        if is_rising:
            rising_count += 1

            existing_stmt = (
                select(RiskAlert)
                .where(
                    and_(
                        RiskAlert.judge_id == judge.id,
                        RiskAlert.alert_type == AlertType.APPEAL_REVERSAL_RISING,
                        RiskAlert.is_resolved == False
                    )
                )
            )
            existing_result = db.execute(existing_stmt)
            existing_alert = existing_result.scalar_one_or_none()

            if not existing_alert:
                user = db.get(User, judge.user_id)
                change_percentage = ((current_rate - previous_rate) / previous_rate * 100) if previous_rate > 0 else 0

                alert = RiskAlert(
                    alert_type=AlertType.APPEAL_REVERSAL_RISING,
                    alert_level=AlertLevel.MEDIUM,
                    judge_id=judge.id,
                    department_id=judge.department_id,
                    title=f"上诉改判率连续上升预警：{user.full_name if user else ''}",
                    message=(
                        f"法官{user.full_name if user else ''}上诉改判率已连续{consecutive_months}个月上升。"
                        f"当前改判率：{current_rate * 100:.2f}%，"
                        f"上月改判率：{previous_rate * 100:.2f}%，"
                        f"变动幅度：{change_percentage:+.2f}%"
                    ),
                    data={
                        "monthly_data": monthly_data,
                        "consecutive_months": consecutive_months,
                        "current_rate": current_rate,
                        "previous_rate": previous_rate,
                        "change_percentage": round(change_percentage, 2)
                    },
                    threshold_value=APPEAL_REVERSAL_RISING_THRESHOLD,
                    actual_value=current_rate,
                    suggestions=[
                        "建议组织案件质量评查",
                        "安排资深法官进行业务指导",
                        "开展改判案件专题分析会",
                        "考虑调整法官分配权重"
                    ]
                )
                db.add(alert)
                db.flush()
                _send_alert_notification_sync(db, alert, user.full_name if user else "")
                alerts_created += 1

    db.commit()

    return {
        "monitored_judges": len(judges),
        "rising_count": rising_count,
        "alerts_created": alerts_created
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.risk_tasks.update_judge_performance")
def update_judge_performance(self):
    db = self.db

    stmt = select(Judge).where(Judge.is_active == True)
    result = db.execute(stmt)
    judges = result.scalars().all()

    updated_count = 0
    now = datetime.utcnow()

    for judge in judges:
        try:
            period_start = datetime(now.year, now.month, 1)
            period_end = now

            pending_cases, closed_cases, backlog_ratio = _calculate_case_backlog_sync(db, judge.id)
            dept_avg = _calculate_department_avg_backlog_sync(db, judge.department_id)

            appeal_stmt = (
                select(Case)
                .where(
                    and_(
                        Case.judge_id == judge.id,
                        Case.status == CaseStatus.CLOSED,
                        Case.closed_date >= period_start,
                        Case.closed_date <= period_end,
                        Case.is_appealed == True
                    )
                )
            )
            appeal_result = db.execute(appeal_stmt)
            appealed_cases = appeal_result.scalars().all()
            appeal_count = len(appealed_cases)
            appeal_reversal_count = sum(1 for c in appealed_cases if c.appeal_result == "reversed")
            appeal_reversal_rate = appeal_reversal_count / appeal_count if appeal_count > 0 else 0.0

            all_closed_stmt = (
                select(Case)
                .where(
                    and_(
                        Case.judge_id == judge.id,
                        Case.status == CaseStatus.CLOSED,
                        Case.closed_date >= period_start,
                        Case.closed_date <= period_end
                    )
                )
            )
            all_closed_result = db.execute(all_closed_stmt)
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
                        Case.judge_id == judge.id,
                        Case.filing_date >= period_start,
                        Case.filing_date <= period_end
                    )
                )
            )
            total_result = db.execute(total_stmt)
            total_cases = total_result.scalar() or 0

            performance_score = (
                closure_rate * 25 +
                within_limit_rate * 25 +
                (1 - appeal_reversal_rate) * 25 +
                mediation_rate * 15 +
                max(0, (90 - avg_days) / 90) * 10
            )

            performance = JudgePerformance(
                judge_id=judge.id,
                period_type="monthly",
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

            db.add(performance)

            judge.performance_score = round(performance_score, 2)
            judge.appeal_reversal_rate = round(appeal_reversal_rate, 4)
            judge.mediation_rate = round(mediation_rate, 4)
            judge.average_closure_days = round(avg_days, 2)
            judge.current_load = pending_cases

            updated_count += 1
            logger.info(f"法官绩效已更新: judge_id={judge.id}, score={performance_score:.2f}")

        except Exception as e:
            logger.error(f"更新法官绩效失败: judge_id={judge.id}, error={str(e)}")
            db.rollback()
            continue

    db.commit()

    return {
        "monitored_judges": len(judges),
        "updated_count": updated_count
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.risk_tasks.generate_risk_alerts")
def generate_risk_alerts(self):
    db = self.db

    stmt = select(Judge).where(Judge.is_active == True)
    result = db.execute(stmt)
    judges = result.scalars().all()

    backlog_alerts = 0
    workload_alerts = 0
    total_alerts = 0

    for judge in judges:
        try:
            pending_cases, closed_cases, backlog_ratio = _calculate_case_backlog_sync(db, judge.id)
            dept_avg = _calculate_department_avg_backlog_sync(db, judge.department_id)

            ratio_to_average = backlog_ratio / dept_avg if dept_avg > 0 else 0

            if ratio_to_average >= BACKLOG_THRESHOLD_RATIO:
                existing_stmt = (
                    select(RiskAlert)
                    .where(
                        and_(
                            RiskAlert.judge_id == judge.id,
                            RiskAlert.alert_type == AlertType.BACKLOG_EXCEEDED,
                            RiskAlert.is_resolved == False
                        )
                    )
                )
                existing_result = db.execute(existing_stmt)
                existing_alert = existing_result.scalar_one_or_none()

                if not existing_alert:
                    user = db.get(User, judge.user_id)
                    department = db.get(Department, judge.department_id)

                    alert = RiskAlert(
                        alert_type=AlertType.BACKLOG_EXCEEDED,
                        alert_level=AlertLevel.HIGH,
                        judge_id=judge.id,
                        department_id=judge.department_id,
                        title=f"案件积压率超标预警：{user.full_name if user else ''}",
                        message=(
                            f"法官{user.full_name if user else ''}当前案件积压率为{ratio_to_average * 100:.1f}%，"
                            f"超过同庭平均水平的{BACKLOG_THRESHOLD_RATIO * 100:.0f}%阈值。"
                            f"待办案件：{pending_cases}件，"
                            f"近30天结案：{closed_cases}件，"
                            f"同庭平均积压率：{dept_avg:.2f}"
                        ),
                        data={
                            "pending_cases": pending_cases,
                            "closed_cases_month": closed_cases,
                            "backlog_ratio": backlog_ratio,
                            "department_avg_backlog": dept_avg,
                            "ratio_to_average": round(ratio_to_average, 2)
                        },
                        threshold_value=BACKLOG_THRESHOLD_RATIO,
                        actual_value=round(ratio_to_average, 2),
                        suggestions=[
                            "建议减少新案件分配量",
                            "考虑案件分流至其他法官",
                            "安排法官助理协助处理",
                            "评估是否需要调整分配权重"
                        ]
                    )
                    db.add(alert)
                    db.flush()
                    _send_alert_notification_sync(db, alert, user.full_name if user else "")
                    backlog_alerts += 1

            load_ratio = judge.current_load / max(judge.max_load, 1)
            if load_ratio >= 0.9:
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
                existing_result = db.execute(existing_stmt)
                existing_alert = existing_result.scalar_one_or_none()

                if not existing_alert:
                    user = db.get(User, judge.user_id)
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
                    db.add(alert)
                    db.flush()
                    _send_alert_notification_sync(db, alert, user.full_name if user else "")
                    workload_alerts += 1

        except Exception as e:
            logger.error(f"生成风险预警失败: judge_id={judge.id}, error={str(e)}")
            continue

    total_alerts = backlog_alerts + workload_alerts
    db.commit()

    return {
        "monitored_judges": len(judges),
        "backlog_alerts": backlog_alerts,
        "workload_alerts": workload_alerts,
        "total_alerts": total_alerts
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.risk_tasks.check_deadline_approaching")
def check_deadline_approaching(self):
    db = self.db
    now = datetime.utcnow()
    warning_days = 7
    warning_date = now + timedelta(days=warning_days)

    stmt = (
        select(Case)
        .where(
            and_(
                Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                Case.deadline <= warning_date,
                Case.deadline >= now
            )
        )
    )
    result = db.execute(stmt)
    approaching_cases = result.scalars().all()

    alerts_created = 0

    for case in approaching_cases:
        try:
            existing_stmt = (
                select(RiskAlert)
                .where(
                    and_(
                        RiskAlert.case_id == case.id,
                        RiskAlert.alert_type == AlertType.DEADLINE_APPROACHING,
                        RiskAlert.is_resolved == False
                    )
                )
            )
            existing_result = db.execute(existing_stmt)
            existing_alert = existing_result.scalar_one_or_none()

            if existing_alert:
                continue

            days_left = (case.deadline - now).days
            judge = db.get(Judge, case.judge_id) if case.judge_id else None
            judge_name = ""
            if judge:
                user = db.get(User, judge.user_id)
                judge_name = user.full_name if user else ""

            alert = RiskAlert(
                alert_type=AlertType.DEADLINE_APPROACHING,
                alert_level=AlertLevel.MEDIUM if days_left <= 3 else AlertLevel.LOW,
                case_id=case.id,
                judge_id=case.judge_id,
                department_id=judge.department_id if judge else None,
                title=f"案件临期预警：{case.case_number}",
                message=(
                    f"案件{case.case_number}（{case.title}）将在{days_left}天后到期。"
                    f"承办法官：{judge_name}，"
                    f"当前状态：{case.status.value if hasattr(case.status, 'value') else case.status}"
                ),
                data={
                    "case_number": case.case_number,
                    "deadline": case.deadline.isoformat(),
                    "days_left": days_left,
                    "case_status": case.status.value if hasattr(case.status, 'value') else case.status
                },
                threshold_value=warning_days,
                actual_value=days_left,
                suggestions=[
                    "请尽快推进案件审理",
                    "必要时申请延长审限",
                    "优先安排开庭"
                ]
            )
            db.add(alert)
            db.flush()
            _send_alert_notification_sync(db, alert, judge_name)
            alerts_created += 1

        except Exception as e:
            logger.error(f"生成临期预警失败: case_id={case.id}, error={str(e)}")
            continue

    db.commit()

    return {
        "approaching_cases": len(approaching_cases),
        "alerts_created": alerts_created
    }
