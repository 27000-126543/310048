from datetime import datetime, timedelta, date
from typing import List, Dict, Any, Optional
from collections import defaultdict
import logging

from celery import Task
from sqlalchemy import and_, func
from sqlalchemy.future import select

from app.tasks.celery_app import celery_app
from app.core.database import get_sync_db
from app.models.hearing import Hearing, HearingNegotiation, HearingStatus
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


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.hearing_tasks.send_hearing_reminders")
def send_hearing_reminders(self):
    db = self.db
    now = datetime.utcnow()
    reminder_time = now + timedelta(hours=24)

    stmt = select(Hearing).where(
        and_(
            Hearing.status.in_([HearingStatus.SCHEDULED, HearingStatus.CONFIRMED]),
            Hearing.start_time > now,
            Hearing.start_time <= reminder_time
        )
    )

    result = db.execute(stmt)
    upcoming_hearings = result.scalars().all()

    sent_count = 0
    for hearing in upcoming_hearings:
        try:
            sent = _send_single_hearing_reminder(db, hearing)
            sent_count += sent
            logger.info(f"已发送庭审提醒: hearing_id={hearing.id}, sent={sent}")
        except Exception as e:
            logger.error(f"发送庭审提醒失败: hearing_id={hearing.id}, error={str(e)}")

    return {
        "upcoming_hearings": len(upcoming_hearings),
        "notifications_sent": sent_count
    }


def _send_single_hearing_reminder(db, hearing: Hearing) -> int:
    case_stmt = select(Case).where(Case.id == hearing.case_id)
    case_result = db.execute(case_stmt)
    case = case_result.scalar_one_or_none()

    if not case:
        return 0

    recipients = []

    if hearing.judge_id:
        judge_stmt = select(Judge).where(Judge.id == hearing.judge_id)
        judge_result = db.execute(judge_stmt)
        judge = judge_result.scalar_one_or_none()
        if judge and judge.user_id:
            recipients.append(judge.user_id)

    for p in (hearing.prosecutors or []):
        if p.get("id"):
            recipients.append(p["id"])

    for p in (hearing.defense_attorneys or []):
        if p.get("id"):
            recipients.append(p["id"])

    for p in (hearing.parties or []):
        if p.get("id"):
            recipients.append(p["id"])

    recipients = list(set(recipients))

    case_number = case.case_number
    hearing_time = hearing.start_time.strftime("%Y年%m月%d日 %H:%M")
    courtroom_name = hearing.courtroom.name if hearing.courtroom else "待定"

    title = f"【庭审提醒】{case_number} 开庭通知"
    content = (
        f"您作为本案参与人，案件将于 {hearing_time} 在 {courtroom_name} 开庭。\n"
        f"案件名称: {case.title}\n"
        f"庭审类型: {hearing.hearing_type}\n"
        f"请提前做好准备，准时参加。"
    )

    sent_count = 0
    for user_id in recipients:
        try:
            notification = Notification(
                user_id=user_id,
                notification_type=NotificationType.HEARING_REMINDER,
                title=title,
                message=content,
                channels=[NotificationChannel.IN_APP],
                hearing_id=hearing.id,
                priority="high",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)

            user_stmt = select(User).where(User.id == user_id)
            user_result = db.execute(user_stmt)
            user = user_result.scalar_one_or_none()

            if user and user.phone:
                sms_notification = Notification(
                    user_id=user_id,
                    notification_type=NotificationType.HEARING_REMINDER,
                    title=title,
                    message=content,
                    channels=[NotificationChannel.SMS],
                    hearing_id=hearing.id,
                    priority="high",
                    scheduled_at=datetime.utcnow()
                )
                db.add(sms_notification)

            sent_count += 1
        except Exception as e:
            logger.error(f"创建通知失败: user_id={user_id}, error={str(e)}")
            continue

    db.commit()
    return sent_count


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.hearing_tasks.send_hearing_notification")
def send_hearing_notification(self, hearing_id: int, notification_type: str, extra_data: Optional[Dict[str, Any]] = None):
    db = self.db

    stmt = select(Hearing).where(Hearing.id == hearing_id)
    result = db.execute(stmt)
    hearing = result.scalar_one_or_none()

    if not hearing:
        return {"error": f"庭审 {hearing_id} 不存在"}

    case_stmt = select(Case).where(Case.id == hearing.case_id)
    case_result = db.execute(case_stmt)
    case = case_result.scalar_one_or_none()

    notification_configs = {
        "scheduled": {
            "title": f"【庭审排期】{case.case_number if case else ''} 已排期",
            "content_template": (
                "案件 {case_number} 已排期。\n"
                "时间: {start_time}\n"
                "地点: {courtroom}\n"
                "请准时参加。"
            ),
            "priority": "high"
        },
        "confirmed": {
            "title": f"【庭审确认】{case.case_number if case else ''} 排期已确认",
            "content_template": (
                "案件 {case_number} 排期已确认。\n"
                "时间: {start_time}\n"
                "地点: {courtroom}\n"
                "请做好庭审准备。"
            ),
            "priority": "high"
        },
        "rescheduled": {
            "title": f"【庭审变更】{case.case_number if case else ''} 排期已调整",
            "content_template": (
                "案件 {case_number} 排期已调整。\n"
                "新时间: {start_time}\n"
                "地点: {courtroom}\n"
                "{change_reason}"
            ),
            "priority": "urgent"
        },
        "cancelled": {
            "title": f"【庭审取消】{case.case_number if case else ''} 庭审已取消",
            "content_template": (
                "案件 {case_number} 庭审已取消。\n"
                "原因: {cancel_reason}\n"
                "如有疑问请联系法院。"
            ),
            "priority": "urgent"
        },
        "reminder_24h": {
            "title": f"【庭审提醒】{case.case_number if case else ''} 24小时后开庭",
            "content_template": (
                "案件 {case_number} 将在24小时后开庭。\n"
                "时间: {start_time}\n"
                "地点: {courtroom}\n"
                "请提前准备相关材料。"
            ),
            "priority": "high"
        },
        "reminder_1h": {
            "title": f"【庭审提醒】{case.case_number if case else ''} 1小时后开庭",
            "content_template": (
                "案件 {case_number} 将在1小时后开庭。\n"
                "时间: {start_time}\n"
                "地点: {courtroom}\n"
                "请准备进入法庭。"
            ),
            "priority": "urgent"
        }
    }

    config = notification_configs.get(notification_type)
    if not config:
        return {"error": f"未知的通知类型: {notification_type}"}

    recipients = []
    if hearing.judge_id:
        judge_stmt = select(Judge).where(Judge.id == hearing.judge_id)
        judge_result = db.execute(judge_stmt)
        judge = judge_result.scalar_one_or_none()
        if judge and judge.user_id:
            recipients.append(judge.user_id)

    for p in (hearing.prosecutors or []):
        if p.get("id"):
            recipients.append(p["id"])
    for p in (hearing.defense_attorneys or []):
        if p.get("id"):
            recipients.append(p["id"])
    for p in (hearing.parties or []):
        if p.get("id"):
            recipients.append(p["id"])

    recipients = list(set(recipients))

    format_data = {
        "case_number": case.case_number if case else "未知案件",
        "start_time": hearing.start_time.strftime("%Y年%m月%d日 %H:%M"),
        "courtroom": hearing.courtroom.name if hearing.courtroom else "待定",
        "change_reason": extra_data.get("change_reason", "") if extra_data else "",
        "cancel_reason": extra_data.get("cancel_reason", "") if extra_data else ""
    }

    content = config["content_template"].format(**format_data)

    sent_count = 0
    for user_id in recipients:
        try:
            notification = Notification(
                user_id=user_id,
                type=NotificationType.HEARING_REMINDER,
                title=config["title"],
                content=content,
                channel=NotificationChannel.IN_APP,
                related_type="hearing",
                related_id=hearing.id,
                priority=config["priority"],
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)
            sent_count += 1
        except Exception as e:
            logger.error(f"创建通知失败: user_id={user_id}, error={str(e)}")

    db.commit()

    return {
        "hearing_id": hearing_id,
        "notification_type": notification_type,
        "recipient_count": len(recipients),
        "notifications_sent": sent_count
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.hearing_tasks.send_negotiation_reminder")
def send_negotiation_reminder(self, negotiation_id: int):
    db = self.db

    stmt = select(HearingNegotiation).where(HearingNegotiation.id == negotiation_id)
    result = db.execute(stmt)
    negotiation = result.scalar_one_or_none()

    if not negotiation:
        return {"error": f"协商记录 {negotiation_id} 不存在"}

    hearing_stmt = select(Hearing).where(Hearing.id == negotiation.hearing_id)
    hearing_result = db.execute(hearing_stmt)
    hearing = hearing_result.scalar_one_or_none()

    case_stmt = select(Case).where(Case.id == hearing.case_id) if hearing else None
    case = db.execute(case_stmt).scalar_one_or_none() if case_stmt else None

    sender_stmt = select(User).where(User.id == negotiation.sender_id)
    sender_result = db.execute(sender_stmt)
    sender = sender_result.scalar_one_or_none()

    sender_name = sender.full_name if sender else "系统"

    proposed_times_text = ""
    if negotiation.proposed_times:
        proposed_times_text = "\n\n推荐的可选时间:\n"
        for i, t in enumerate(negotiation.proposed_times, 1):
            start = datetime.fromisoformat(t["start_time"]) if isinstance(t["start_time"], str) else t["start_time"]
            end = datetime.fromisoformat(t["end_time"]) if isinstance(t["end_time"], str) else t["end_time"]
            proposed_times_text += f"  {i}. {start.strftime('%Y-%m-%d %H:%M')} - {end.strftime('%H:%M')}\n"

    deadline_text = ""
    if negotiation.response_deadline:
        deadline_text = f"\n请在 {negotiation.response_deadline.strftime('%Y-%m-%d %H:%M')} 前回复。"

    title = f"【排期协商】{case.case_number if case else ''} 排期需要您确认"
    content = (
        f"{sender_name} 发起了庭审排期协商。\n\n"
        f"案件: {case.title if case else '未知案件'}\n"
        f"消息: {negotiation.message}\n"
        f"{proposed_times_text}"
        f"{deadline_text}\n\n"
        f"请登录系统查看详情并回复。"
    )

    sent_count = 0
    for recipient_id in (negotiation.recipient_ids or []):
        try:
            notification = Notification(
                user_id=recipient_id,
                type=NotificationType.SYSTEM,
                title=title,
                content=content,
                channel=NotificationChannel.IN_APP,
                related_type="hearing_negotiation",
                related_id=negotiation.id,
                priority="high",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)

            user_stmt = select(User).where(User.id == recipient_id)
            user_result = db.execute(user_stmt)
            user = user_result.scalar_one_or_none()

            if user and user.phone:
                sms_notification = Notification(
                    user_id=recipient_id,
                    type=NotificationType.SYSTEM,
                    title=title,
                    content=content,
                    channel=NotificationChannel.SMS,
                    related_type="hearing_negotiation",
                    related_id=negotiation.id,
                    priority="high",
                    scheduled_at=datetime.utcnow()
                )
                db.add(sms_notification)

            sent_count += 1
        except Exception as e:
            logger.error(f"创建协商通知失败: user_id={recipient_id}, error={str(e)}")

    db.commit()

    return {
        "negotiation_id": negotiation_id,
        "recipient_count": len(negotiation.recipient_ids or []),
        "notifications_sent": sent_count
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.hearing_tasks.check_negotiation_deadlines")
def check_negotiation_deadlines(self):
    db = self.db
    now = datetime.utcnow()

    stmt = select(HearingNegotiation).where(
        and_(
            HearingNegotiation.status == "pending",
            HearingNegotiation.response_deadline <= now
        )
    )

    result = db.execute(stmt)
    expired_negotiations = result.scalars().all()

    expired_count = 0
    for negotiation in expired_negotiations:
        try:
            negotiation.status = "expired"
            hearing_stmt = select(Hearing).where(Hearing.id == negotiation.hearing_id)
            hearing_result = db.execute(hearing_stmt)
            hearing = hearing_result.scalar_one_or_none()
            if hearing:
                hearing.negotiation_status = "timeout"

            title = "【排期协商】协商已超时"
            content = (
                f"您发起的排期协商已超时未收到回复。\n"
                f"请重新发起协商或直接安排排期。"
            )

            notification = Notification(
                user_id=negotiation.sender_id,
                type=NotificationType.SYSTEM,
                title=title,
                content=content,
                channel=NotificationChannel.IN_APP,
                related_type="hearing_negotiation",
                related_id=negotiation.id,
                priority="normal",
                scheduled_at=now
            )
            db.add(notification)

            expired_count += 1
        except Exception as e:
            logger.error(f"处理超时协商失败: negotiation_id={negotiation.id}, error={str(e)}")

    db.commit()

    return {
        "expired_negotiations": expired_count
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.hearing_tasks.update_hearing_status")
def update_hearing_status(self):
    db = self.db
    now = datetime.utcnow()

    in_progress_stmt = select(Hearing).where(
        and_(
            Hearing.status == HearingStatus.CONFIRMED,
            Hearing.start_time <= now,
            Hearing.end_time > now
        )
    )
    in_progress_result = db.execute(in_progress_stmt)
    in_progress_hearings = in_progress_result.scalars().all()

    for hearing in in_progress_hearings:
        hearing.status = HearingStatus.IN_PROGRESS
        hearing.actual_start_time = now
        logger.info(f"庭审状态更新为进行中: hearing_id={hearing.id}")

    completed_stmt = select(Hearing).where(
        and_(
            Hearing.status == HearingStatus.IN_PROGRESS,
            Hearing.end_time <= now
        )
    )
    completed_result = db.execute(completed_stmt)
    completed_hearings = completed_result.scalars().all()

    for hearing in completed_hearings:
        hearing.status = HearingStatus.COMPLETED
        hearing.actual_end_time = now
        logger.info(f"庭审状态更新为已完成: hearing_id={hearing.id}")

    db.commit()

    return {
        "in_progress_hearings": len(in_progress_hearings),
        "completed_hearings": len(completed_hearings)
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.hearing_tasks.send_daily_hearing_schedule")
def send_daily_hearing_schedule(self):
    db = self.db
    today = date.today()
    tomorrow = today + timedelta(days=1)

    stmt = select(Hearing).where(
        and_(
            Hearing.status.in_([HearingStatus.SCHEDULED, HearingStatus.CONFIRMED]),
            func.date(Hearing.start_time) == tomorrow
        )
    ).order_by(Hearing.start_time)

    result = db.execute(stmt)
    tomorrow_hearings = result.scalars().all()

    judge_hearings: Dict[int, List[Hearing]] = defaultdict(list)
    for hearing in tomorrow_hearings:
        if hearing.judge_id:
            judge_hearings[hearing.judge_id].append(hearing)

    sent_count = 0
    for judge_id, hearings in judge_hearings.items():
        try:
            judge_stmt = select(Judge).where(Judge.id == judge_id)
            judge_result = db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()

            if not judge or not judge.user_id:
                continue

            schedule_text = "\n\n".join([
                f"[{h.start_time.strftime('%H:%M')}-{h.end_time.strftime('%H:%M')}] "
                f"{h.hearing_type} - {h.case.case_number if h.case else '未知'}"
                f" ({h.courtroom.name if h.courtroom else '待定'})"
                for h in hearings
            ])

            title = f"【每日排期】{tomorrow.strftime('%Y-%m-%d')} 您的庭审安排"
            content = (
                f"明天您共有 {len(hearings)} 场庭审安排：\n\n"
                f"{schedule_text}\n\n"
                f"请提前做好准备。"
            )

            notification = Notification(
                user_id=judge.user_id,
                type=NotificationType.HEARING_REMINDER,
                title=title,
                content=content,
                channel=NotificationChannel.IN_APP,
                related_type="hearing",
                priority="normal",
                scheduled_at=datetime.utcnow()
            )
            db.add(notification)
            sent_count += 1
        except Exception as e:
            logger.error(f"发送每日排期失败: judge_id={judge_id}, error={str(e)}")

    db.commit()

    return {
        "tomorrow_hearings": len(tomorrow_hearings),
        "judges_notified": sent_count
    }
