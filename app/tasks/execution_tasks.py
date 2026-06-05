from datetime import datetime, timedelta
from typing import Dict, Any, Optional
from collections import defaultdict
import logging

from celery import Task
from sqlalchemy import and_, func
from sqlalchemy.future import select

from app.tasks.celery_app import celery_app
from app.core.database import get_sync_db
from app.models.execution import (
    ExecutionTask, PropertyClue, ExecutionStatus, ExecutionAction,
    ExecutionStatusHistory
)
from app.models.judgment import Judgment, JudgmentStatus
from app.models.case import Case
from app.models.user import User, Judge
from app.models.notification import Notification, NotificationType, NotificationChannel

logger = logging.getLogger(__name__)

EXECUTION_DEADLINE_DAYS = 180
OVERDUE_ESCALATION_DAYS = 30
PROGRESS_REMINDER_DAYS = 15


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


def _generate_execution_number(db) -> str:
    current_year = datetime.now().year
    stmt = (
        select(func.count(ExecutionTask.id))
        .where(func.extract('year', ExecutionTask.application_date) == current_year)
    )
    result = db.execute(stmt)
    count = result.scalar() or 0
    sequence = count + 1
    return f"({current_year})执字第{sequence:06d}号"


def _create_status_history(
    db,
    execution_task_id: int,
    old_status: Optional[ExecutionStatus],
    new_status: ExecutionStatus,
    changed_by: int,
    remarks: Optional[str] = None
):
    history = ExecutionStatusHistory(
        execution_task_id=execution_task_id,
        old_status=old_status.value if old_status else None,
        new_status=new_status.value,
        changed_by=changed_by,
        remarks=remarks
    )
    db.add(history)


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.execution_tasks.auto_generate_execution_tasks")
def auto_generate_execution_tasks(self):
    db = self.db
    now = datetime.utcnow()

    stmt = (
        select(Judgment)
        .where(
            and_(
                Judgment.status == JudgmentStatus.EFFECTIVE.value,
                Judgment.effective_date.isnot(None)
            )
        )
    )
    result = db.execute(stmt)
    effective_judgments = result.scalars().all()

    created_count = 0
    for judgment in effective_judgments:
        try:
            existing_stmt = select(ExecutionTask).where(
                ExecutionTask.case_id == judgment.case_id
            )
            existing_result = db.execute(existing_stmt)
            existing_task = existing_result.scalar_one_or_none()

            if existing_task:
                continue

            case_stmt = select(Case).where(Case.id == judgment.case_id)
            case_result = db.execute(case_stmt)
            case = case_result.scalar_one_or_none()

            if not case:
                continue

            execution_number = _generate_execution_number(db)
            judgment_amount = judgment.disposition.get("amount", 0.0) if judgment.disposition else 0.0

            task = ExecutionTask(
                case_id=judgment.case_id,
                execution_number=execution_number,
                status=ExecutionStatus.PENDING.value,
                applicant=case.plaintiff or [],
                respondent=case.defendant or [],
                judgment_amount=judgment_amount,
                remaining_amount=judgment_amount,
                interest_amount=0.0,
                court_fees=0.0,
                execution_fees=0.0,
                priority="normal",
                region=case.extra_data.get("region") if case.extra_data else None,
                difficulty_score=case.complexity_score,
                deadline=now + timedelta(days=EXECUTION_DEADLINE_DAYS),
                metadata={
                    "judgment_id": judgment.id,
                    "judgment_number": judgment.judgment_number,
                    "effective_date": judgment.effective_date.isoformat() if judgment.effective_date else None,
                    "disposition": judgment.disposition
                }
            )

            db.add(task)
            db.flush()

            _create_status_history(
                db,
                execution_task_id=task.id,
                old_status=None,
                new_status=ExecutionStatus.PENDING,
                changed_by=1,
                remarks="执行任务自动创建"
            )

            db.commit()
            created_count += 1
            logger.info(f"自动生成执行任务: case_id={judgment.case_id}, task_id={task.id}")

            _send_execution_created_notification(db, task, case)

        except Exception as e:
            db.rollback()
            logger.error(f"生成执行任务失败: case_id={judgment.case_id}, error={str(e)}")
            continue

    return {
        "effective_judgments": len(effective_judgments),
        "tasks_created": created_count
    }


def _send_execution_created_notification(db, task: ExecutionTask, case: Case):
    try:
        title = f"【执行通知】{task.execution_number} 执行任务已创建"
        content = (
            f"案件 {case.case_number} 判决已生效，执行任务已创建。\n"
            f"执行案号: {task.execution_number}\n"
            f"案件名称: {case.title}\n"
            f"执行标的: {task.judgment_amount}元\n"
            f"请及时分配执行法官。"
        )

        admin_stmt = select(User).where(User.is_active == True).limit(5)
        admin_result = db.execute(admin_stmt)
        admins = admin_result.scalars().all()

        for admin in admins:
            notification = Notification(
                user_id=admin.id,
                notification_type=NotificationType.EXECUTION_REMINDER,
                title=title,
                message=content,
                channels=[NotificationChannel.IN_APP],
                priority="high",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)

        db.commit()
    except Exception as e:
        logger.error(f"发送执行创建通知失败: task_id={task.id}, error={str(e)}")


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.execution_tasks.check_execution_overdue")
def check_execution_overdue(self):
    db = self.db
    now = datetime.utcnow()

    stmt = select(ExecutionTask).where(
        and_(
            ExecutionTask.deadline.isnot(None),
            ExecutionTask.deadline < now,
            ExecutionTask.status.notin_([
                ExecutionStatus.COMPLETED.value,
                ExecutionStatus.TERMINATED.value,
                ExecutionStatus.SUSPENDED.value
            ]),
            ExecutionTask.is_overdue == False
        )
    )

    result = db.execute(stmt)
    overdue_tasks = result.scalars().all()

    overdue_count = 0
    for task in overdue_tasks:
        try:
            task.is_overdue = True
            task.overdue_days = (now - task.deadline).days
            task.status = ExecutionStatus.OVERDUE.value

            _create_status_history(
                db,
                execution_task_id=task.id,
                old_status=ExecutionStatus(task.status) if task.status else None,
                new_status=ExecutionStatus.OVERDUE,
                changed_by=1,
                remarks=f"执行超期，已超期{task.overdue_days}天"
            )

            db.commit()
            overdue_count += 1

            _send_overdue_notification(db, task)

            logger.warning(f"执行任务超期: task_id={task.id}, overdue_days={task.overdue_days}")
        except Exception as e:
            db.rollback()
            logger.error(f"处理超期任务失败: task_id={task.id}, error={str(e)}")
            continue

    return {
        "overdue_tasks_found": len(overdue_tasks),
        "overdue_tasks_processed": overdue_count
    }


def _send_overdue_notification(db, task: ExecutionTask):
    try:
        title = f"【执行预警】{task.execution_number} 执行超期"
        content = (
            f"执行任务 {task.execution_number} 已超期 {task.overdue_days} 天。\n"
            f"剩余未执行金额: {task.remaining_amount}元\n"
            f"请尽快处理，超期30天将自动升级至执行局长督办。"
        )

        recipients = []
        if task.judge_id:
            judge_stmt = select(Judge).where(Judge.id == task.judge_id)
            judge_result = db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()
            if judge and judge.user_id:
                recipients.append(judge.user_id)

        admin_stmt = select(User).where(User.is_active == True).limit(3)
        admin_result = db.execute(admin_stmt)
        admins = admin_result.scalars().all()
        for admin in admins:
            recipients.append(admin.id)

        recipients = list(set(recipients))

        for user_id in recipients:
            notification = Notification(
                user_id=user_id,
                notification_type=NotificationType.EXECUTION_REMINDER,
                title=title,
                message=content,
                channels=[NotificationChannel.IN_APP],
                priority="urgent",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)

        db.commit()
    except Exception as e:
        logger.error(f"发送超期通知失败: task_id={task.id}, error={str(e)}")


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.execution_tasks.escalate_overdue_tasks")
def escalate_overdue_tasks(self):
    db = self.db
    now = datetime.utcnow()

    stmt = select(ExecutionTask).where(
        and_(
            ExecutionTask.is_overdue == True,
            ExecutionTask.overdue_days >= OVERDUE_ESCALATION_DAYS,
            ExecutionTask.is_escalated == False,
            ExecutionTask.status.notin_([
                ExecutionStatus.COMPLETED.value,
                ExecutionStatus.TERMINATED.value,
                ExecutionStatus.SUSPENDED.value
            ])
        )
    )

    result = db.execute(stmt)
    escalate_tasks = result.scalars().all()

    director_stmt = select(User).where(User.is_active == True)
    director_result = db.execute(director_stmt)
    director = director_result.scalars().first()
    director_id = director.id if director else 1

    escalated_count = 0
    for task in escalate_tasks:
        try:
            task.is_escalated = True
            task.escalated_at = now
            task.escalated_to = director_id
            task.escalation_reason = f"执行超期{task.overdue_days}天，自动升级至执行局长督办"
            task.status = ExecutionStatus.ESCALATED.value

            _create_status_history(
                db,
                execution_task_id=task.id,
                old_status=ExecutionStatus.OVERDUE,
                new_status=ExecutionStatus.ESCALATED,
                changed_by=1,
                remarks=task.escalation_reason
            )

            db.commit()
            escalated_count += 1

            _send_escalation_notification(db, task, director_id)

            logger.warning(f"执行任务升级督办: task_id={task.id}, overdue_days={task.overdue_days}")
        except Exception as e:
            db.rollback()
            logger.error(f"升级督办失败: task_id={task.id}, error={str(e)}")
            continue

    return {
        "tasks_to_escalate": len(escalate_tasks),
        "tasks_escalated": escalated_count
    }


def _send_escalation_notification(db, task: ExecutionTask, director_id: int):
    try:
        title = f"【督办通知】{task.execution_number} 已升级至执行局长督办"
        content = (
            f"执行任务 {task.execution_number} 已超期 {task.overdue_days} 天，已自动升级至执行局长督办。\n"
            f"剩余未执行金额: {task.remaining_amount}元\n"
            f"请执行局长关注并督促办理。"
        )

        recipients = [director_id]

        if task.judge_id:
            judge_stmt = select(Judge).where(Judge.id == task.judge_id)
            judge_result = db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()
            if judge and judge.user_id:
                recipients.append(judge.user_id)

        for user_id in recipients:
            notification = Notification(
                user_id=user_id,
                notification_type=NotificationType.EXECUTION_REMINDER,
                title=title,
                message=content,
                channels=[NotificationChannel.IN_APP, NotificationChannel.SMS],
                priority="urgent",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)

        db.commit()
    except Exception as e:
        logger.error(f"发送督办通知失败: task_id={task.id}, error={str(e)}")


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.execution_tasks.send_execution_progress_reminders")
def send_execution_progress_reminders(self):
    db = self.db
    now = datetime.utcnow()
    reminder_threshold = now - timedelta(days=PROGRESS_REMINDER_DAYS)

    stmt = select(ExecutionTask).where(
        and_(
            ExecutionTask.status.in_([
                ExecutionStatus.ASSIGNED.value,
                ExecutionStatus.IN_PROGRESS.value,
                ExecutionStatus.PROPERTY_DISCOVERY.value,
                ExecutionStatus.ASSET_FROZEN.value,
                ExecutionStatus.AUCTION.value,
                ExecutionStatus.DISTRIBUTION.value
            ]),
            ExecutionTask.judge_id.isnot(None),
            ExecutionTask.updated_at < reminder_threshold
        )
    )

    result = db.execute(stmt)
    tasks_needing_reminder = result.scalars().all()

    reminder_count = 0
    for task in tasks_needing_reminder:
        try:
            _send_single_progress_reminder(db, task)
            reminder_count += 1
            logger.info(f"已发送执行进度提醒: task_id={task.id}")
        except Exception as e:
            logger.error(f"发送进度提醒失败: task_id={task.id}, error={str(e)}")

    return {
        "tasks_needing_reminder": len(tasks_needing_reminder),
        "reminders_sent": reminder_count
    }


def _send_single_progress_reminder(db, task: ExecutionTask):
    try:
        judge_stmt = select(Judge).where(Judge.id == task.judge_id)
        judge_result = db.execute(judge_stmt)
        judge = judge_result.scalar_one_or_none()

        if not judge or not judge.user_id:
            return

        title = f"【执行提醒】{task.execution_number} 请及时更新执行进度"
        content = (
            f"执行任务 {task.execution_number} 已超过 {PROGRESS_REMINDER_DAYS} 天未更新进度。\n"
            f"当前状态: {task.status}\n"
            f"剩余未执行金额: {task.remaining_amount}元\n"
            f"请及时更新执行进展。"
        )

        notification = Notification(
            user_id=judge.user_id,
            notification_type=NotificationType.EXECUTION_REMINDER,
            title=title,
            message=content,
            channels=[NotificationChannel.IN_APP],
            priority="normal",
            scheduled_at=datetime.utcnow()
        )
        db.add(notification)
        db.commit()
    except Exception as e:
        logger.error(f"发送单条进度提醒失败: task_id={task.id}, error={str(e)}")


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.execution_tasks.send_auction_reminders")
def send_auction_reminders(self):
    db = self.db
    now = datetime.utcnow()
    auction_start_soon = now + timedelta(days=7)

    stmt = select(ExecutionAction).where(
        and_(
            ExecutionAction.action_type == "auction",
            ExecutionAction.status == "pending",
            ExecutionAction.action_date <= auction_start_soon,
            ExecutionAction.action_date > now
        )
    )

    result = db.execute(stmt)
    upcoming_auctions = result.scalars().all()

    reminder_count = 0
    for action in upcoming_auctions:
        try:
            task = db.get(ExecutionTask, action.execution_task_id)
            if not task:
                continue

            _send_single_auction_reminder(db, task, action)
            reminder_count += 1
            logger.info(f"已发送拍卖提醒: action_id={action.id}")
        except Exception as e:
            logger.error(f"发送拍卖提醒失败: action_id={action.id}, error={str(e)}")

    return {
        "upcoming_auctions": len(upcoming_auctions),
        "reminders_sent": reminder_count
    }


def _send_single_auction_reminder(db, task: ExecutionTask, action: ExecutionAction):
    try:
        title = f"【拍卖提醒】{task.execution_number} 拍卖即将开始"
        content = (
            f"执行任务 {task.execution_number} 的财产拍卖即将开始。\n"
            f"拍卖标的: {action.title}\n"
            f"拍卖时间: {action.action_date.strftime('%Y年%m月%d日 %H:%M')}\n"
            f"请做好拍卖准备工作。"
        )

        recipients = []
        if task.judge_id:
            judge_stmt = select(Judge).where(Judge.id == task.judge_id)
            judge_result = db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()
            if judge and judge.user_id:
                recipients.append(judge.user_id)

        for applicant in (task.applicant or []):
            if applicant.get("id"):
                recipients.append(applicant["id"])

        recipients = list(set(recipients))

        for user_id in recipients:
            notification = Notification(
                user_id=user_id,
                notification_type=NotificationType.EXECUTION_REMINDER,
                title=title,
                message=content,
                channels=[NotificationChannel.IN_APP],
                priority="high",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)

        db.commit()
    except Exception as e:
        logger.error(f"发送单条拍卖提醒失败: action_id={action.id}, error={str(e)}")


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.execution_tasks.generate_execution_statistics_report")
def generate_execution_statistics_report(self):
    db = self.db
    now = datetime.utcnow()
    today = now.date()

    total_stmt = select(func.count(ExecutionTask.id))
    total_result = db.execute(total_stmt)
    total = total_result.scalar() or 0

    status_counts = {}
    for status in ExecutionStatus:
        count_stmt = select(func.count(ExecutionTask.id)).where(
            ExecutionTask.status == status.value
        )
        count_result = db.execute(count_stmt)
        status_counts[status.value] = count_result.scalar() or 0

    overdue_stmt = select(func.count(ExecutionTask.id)).where(
        ExecutionTask.is_overdue == True
    )
    overdue_result = db.execute(overdue_stmt)
    overdue = overdue_result.scalar() or 0

    escalated_stmt = select(func.count(ExecutionTask.id)).where(
        ExecutionTask.is_escalated == True
    )
    escalated_result = db.execute(escalated_stmt)
    escalated = escalated_result.scalar() or 0

    amount_stmt = select(
        func.sum(ExecutionTask.judgment_amount),
        func.sum(ExecutionTask.executed_amount)
    )
    amount_result = db.execute(amount_stmt)
    total_judgment, total_executed = amount_result.one()
    total_judgment = total_judgment or 0.0
    total_executed = total_executed or 0.0

    execution_rate = (total_executed / total_judgment * 100) if total_judgment > 0 else 0.0

    new_today_stmt = select(func.count(ExecutionTask.id)).where(
        func.date(ExecutionTask.created_at) == today
    )
    new_today_result = db.execute(new_today_stmt)
    new_today = new_today_result.scalar() or 0

    completed_today_stmt = select(func.count(ExecutionTask.id)).where(
        and_(
            func.date(ExecutionTask.completed_date) == today,
            ExecutionTask.status == ExecutionStatus.COMPLETED.value
        )
    )
    completed_today_result = db.execute(completed_today_stmt)
    completed_today = completed_today_result.scalar() or 0

    judge_load_stmt = (
        select(Judge.id, func.count(ExecutionTask.id).label('task_count'))
        .outerjoin(ExecutionTask, and_(
            ExecutionTask.judge_id == Judge.id,
            ExecutionTask.status.notin_([
                ExecutionStatus.COMPLETED.value,
                ExecutionStatus.TERMINATED.value
            ])
        ))
        .where(Judge.is_active == True)
        .group_by(Judge.id)
        .order_by(func.count(ExecutionTask.id).desc())
    )
    judge_load_result = db.execute(judge_load_stmt)
    judge_loads = judge_load_result.all()

    judge_load_summary = []
    for judge_id, task_count in judge_loads:
        judge = db.get(Judge, judge_id)
        if judge:
            user = db.get(User, judge.user_id)
            judge_load_summary.append({
                "judge_id": judge_id,
                "judge_name": user.full_name if user else "",
                "current_tasks": task_count,
                "max_load": judge.max_load,
                "load_ratio": round(task_count / max(judge.max_load, 1) * 100, 2)
            })

    report = {
        "report_date": today.isoformat(),
        "generated_at": now.isoformat(),
        "total_tasks": total,
        "new_today": new_today,
        "completed_today": completed_today,
        "status_breakdown": status_counts,
        "overdue_tasks": overdue,
        "escalated_tasks": escalated,
        "total_judgment_amount": total_judgment,
        "total_executed_amount": total_executed,
        "execution_rate": round(execution_rate, 2),
        "judge_workload": judge_load_summary
    }

    logger.info(f"生成执行统计报表: date={today.isoformat()}")

    return report
