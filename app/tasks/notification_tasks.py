from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
import logging
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import json

from celery import Task
from sqlalchemy import select, and_, func, update, delete
import redis.asyncio as redis
import aiohttp

from app.tasks.celery_app import celery_app
from app.core.database import get_sync_db
from app.core.config import settings
from app.models.notification import (
    Notification, PushSubscription, MessageQueue,
    NotificationType, NotificationChannel, NotificationPriority
)
from app.models.case import Case, CaseStatus
from app.models.user import User, Judge
from app.models.hearing import Hearing
from app.schemas.notification import (
    CaseStatusChangeNotification, CaseAssignedNotification,
    EvidenceReviewNotification, HearingScheduledNotification,
    OverdueReminderNotification, RiskAlertNotification
)

logger = logging.getLogger(__name__)

RETRY_BACKOFF_MULTIPLIER = 60
MAX_RETRY_DELAY = 3600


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


def _get_retry_delay(retry_count: int) -> int:
    delay = RETRY_BACKOFF_MULTIPLIER * (2 ** retry_count)
    return min(delay, MAX_RETRY_DELAY)


def _send_email_sync(recipient: str, subject: str, content: str) -> bool:
    try:
        msg = MIMEMultipart()
        msg["From"] = settings.SMTP_USER
        msg["To"] = recipient
        msg["Subject"] = subject

        msg.attach(MIMEText(content, "plain", "utf-8"))

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)

        logger.info(f"邮件发送成功: recipient={recipient}")
        return True
    except Exception as e:
        logger.error(f"邮件发送失败: recipient={recipient}, error={str(e)}")
        return False


def _send_sms_sync(recipient: str, content: str) -> bool:
    try:
        logger.info(f"SMS发送模拟: recipient={recipient}, content={content[:50]}...")
        return True
    except Exception as e:
        logger.error(f"SMS发送失败: recipient={recipient}, error={str(e)}")
        return False


def _send_push_sync(subscription: PushSubscription, title: str, body: str, data: Optional[Dict[str, Any]] = None) -> bool:
    try:
        import pywebpush
        vapid_private_key = settings.VAPID_PRIVATE_KEY if hasattr(settings, "VAPID_PRIVATE_KEY") else None
        vapid_claim = settings.VAPID_CLAIM if hasattr(settings, "VAPID_CLAIM") else {"sub": "mailto:admin@court.gov.cn"}

        payload = json.dumps({
            "title": title,
            "body": body,
            "data": data or {},
            "icon": "/favicon.ico"
        }, ensure_ascii=False)

        result = pywebpush.webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {
                    "p256dh": subscription.p256dh,
                    "auth": subscription.auth
                }
            },
            data=payload,
            vapid_private_key=vapid_private_key,
            vapid_claims=vapid_claim
        )

        if result.status_code == 201:
            logger.info(f"推送成功: subscription_id={subscription.id}")
            return True
        else:
            logger.warning(f"推送返回非201状态: status={result.status_code}, subscription_id={subscription.id}")
            return False

    except ImportError:
        logger.warning("pywebpush未安装，跳过推送发送")
        return False
    except Exception as e:
        logger.error(f"推送失败: subscription_id={subscription.id}, error={str(e)}")
        return False


def _send_in_app_sync(notification: Notification) -> bool:
    try:
        notification.is_read = False
        logger.info(f"站内信创建成功: notification_id={notification.id}, user_id={notification.user_id}")
        return True
    except Exception as e:
        logger.error(f"站内信发送失败: notification_id={notification.id}, error={str(e)}")
        return False


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.send_email")
def send_email(self, queue_id: int):
    db = self.db

    queue_item = db.get(MessageQueue, queue_id)
    if not queue_item:
        return {"status": "error", "message": "消息队列项不存在"}

    if queue_item.status == "sent":
        return {"status": "skipped", "message": "消息已发送"}

    if queue_item.retry_count >= queue_item.max_retries:
        queue_item.status = "failed"
        queue_item.error_message = "已达到最大重试次数"
        db.commit()
        return {"status": "failed", "message": "已达到最大重试次数"}

    try:
        success = _send_email_sync(queue_item.recipient, queue_item.subject, queue_item.content)

        if success:
            queue_item.status = "sent"
            queue_item.sent_at = datetime.utcnow()

            notification = db.get(Notification, queue_item.notification_id)
            if notification:
                if notification.sent_channels is None:
                    notification.sent_channels = []
                if NotificationChannel.EMAIL.value not in notification.sent_channels:
                    notification.sent_channels.append(NotificationChannel.EMAIL.value)

            db.commit()
            logger.info(f"邮件任务完成: queue_id={queue_id}")
            return {"status": "success", "queue_id": queue_id}
        else:
            raise Exception("邮件发送失败")

    except Exception as e:
        queue_item.retry_count += 1
        queue_item.error_message = str(e)

        if queue_item.retry_count >= queue_item.max_retries:
            queue_item.status = "failed"

            notification = db.get(Notification, queue_item.notification_id)
            if notification:
                if notification.failed_channels is None:
                    notification.failed_channels = []
                if NotificationChannel.EMAIL.value not in notification.failed_channels:
                    notification.failed_channels.append(NotificationChannel.EMAIL.value)

        db.commit()

        retry_delay = _get_retry_delay(queue_item.retry_count)
        self.retry(countdown=retry_delay, exc=e)

        return {"status": "retry", "message": str(e), "retry_count": queue_item.retry_count}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.send_sms")
def send_sms(self, queue_id: int):
    db = self.db

    queue_item = db.get(MessageQueue, queue_id)
    if not queue_item:
        return {"status": "error", "message": "消息队列项不存在"}

    if queue_item.status == "sent":
        return {"status": "skipped", "message": "消息已发送"}

    if queue_item.retry_count >= queue_item.max_retries:
        queue_item.status = "failed"
        queue_item.error_message = "已达到最大重试次数"
        db.commit()
        return {"status": "failed", "message": "已达到最大重试次数"}

    try:
        success = _send_sms_sync(queue_item.recipient, queue_item.content)

        if success:
            queue_item.status = "sent"
            queue_item.sent_at = datetime.utcnow()

            notification = db.get(Notification, queue_item.notification_id)
            if notification:
                if notification.sent_channels is None:
                    notification.sent_channels = []
                if NotificationChannel.SMS.value not in notification.sent_channels:
                    notification.sent_channels.append(NotificationChannel.SMS.value)

            db.commit()
            logger.info(f"SMS任务完成: queue_id={queue_id}")
            return {"status": "success", "queue_id": queue_id}
        else:
            raise Exception("SMS发送失败")

    except Exception as e:
        queue_item.retry_count += 1
        queue_item.error_message = str(e)

        if queue_item.retry_count >= queue_item.max_retries:
            queue_item.status = "failed"

            notification = db.get(Notification, queue_item.notification_id)
            if notification:
                if notification.failed_channels is None:
                    notification.failed_channels = []
                if NotificationChannel.SMS.value not in notification.failed_channels:
                    notification.failed_channels.append(NotificationChannel.SMS.value)

        db.commit()

        retry_delay = _get_retry_delay(queue_item.retry_count)
        self.retry(countdown=retry_delay, exc=e)

        return {"status": "retry", "message": str(e), "retry_count": queue_item.retry_count}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.send_push")
def send_push(self, queue_id: int):
    db = self.db

    queue_item = db.get(MessageQueue, queue_id)
    if not queue_item:
        return {"status": "error", "message": "消息队列项不存在"}

    if queue_item.status == "sent":
        return {"status": "skipped", "message": "消息已发送"}

    if queue_item.retry_count >= queue_item.max_retries:
        queue_item.status = "failed"
        queue_item.error_message = "已达到最大重试次数"
        db.commit()
        return {"status": "failed", "message": "已达到最大重试次数"}

    try:
        notification = db.get(Notification, queue_item.notification_id)
        if not notification:
            raise Exception("通知不存在")

        user = db.get(User, notification.user_id)
        if not user:
            raise Exception("用户不存在")

        stmt = select(PushSubscription).where(
            and_(
                PushSubscription.user_id == user.id,
                PushSubscription.is_active == True
            )
        )
        result = db.execute(stmt)
        subscriptions = result.scalars().all()

        if not subscriptions:
            queue_item.status = "skipped"
            queue_item.error_message = "用户无有效推送订阅"
            db.commit()
            return {"status": "skipped", "message": "用户无有效推送订阅"}

        success_count = 0
        for subscription in subscriptions:
            success = _send_push_sync(
                subscription=subscription,
                title=queue_item.subject or notification.title,
                body=queue_item.content,
                data=notification.data
            )
            if success:
                success_count += 1
                subscription.last_used = datetime.utcnow()

        if success_count > 0:
            queue_item.status = "sent"
            queue_item.sent_at = datetime.utcnow()
            queue_item.response_data = {"success_count": success_count, "total_count": len(subscriptions)}

            if notification.sent_channels is None:
                notification.sent_channels = []
            if NotificationChannel.PUSH.value not in notification.sent_channels:
                notification.sent_channels.append(NotificationChannel.PUSH.value)

            db.commit()
            logger.info(f"推送任务完成: queue_id={queue_id}, success={success_count}/{len(subscriptions)}")
            return {"status": "success", "queue_id": queue_id, "success_count": success_count}
        else:
            raise Exception("所有推送均失败")

    except Exception as e:
        queue_item.retry_count += 1
        queue_item.error_message = str(e)

        if queue_item.retry_count >= queue_item.max_retries:
            queue_item.status = "failed"

            notification = db.get(Notification, queue_item.notification_id)
            if notification:
                if notification.failed_channels is None:
                    notification.failed_channels = []
                if NotificationChannel.PUSH.value not in notification.failed_channels:
                    notification.failed_channels.append(NotificationChannel.PUSH.value)

        db.commit()

        retry_delay = _get_retry_delay(queue_item.retry_count)
        self.retry(countdown=retry_delay, exc=e)

        return {"status": "retry", "message": str(e), "retry_count": queue_item.retry_count}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.process_notification_channels")
def process_notification_channels(self, notification_id: int):
    db = self.db

    notification = db.get(Notification, notification_id)
    if not notification:
        return {"status": "error", "message": "通知不存在"}

    if notification.sent_at:
        return {"status": "skipped", "message": "通知已处理"}

    channels = notification.channels or []
    queue_items_created = 0

    if NotificationChannel.IN_APP.value in channels:
        if _send_in_app_sync(notification):
            if notification.sent_channels is None:
                notification.sent_channels = []
            if NotificationChannel.IN_APP.value not in notification.sent_channels:
                notification.sent_channels.append(NotificationChannel.IN_APP.value)
            queue_items_created += 1

    user = db.get(User, notification.user_id)
    if not user:
        notification.status = "failed"
        db.commit()
        return {"status": "error", "message": "用户不存在"}

    if NotificationChannel.EMAIL.value in channels and user.email:
        queue_item = MessageQueue(
            notification_id=notification.id,
            channel=NotificationChannel.EMAIL.value,
            recipient=user.email,
            subject=notification.title,
            content=notification.message,
            priority=notification.priority,
            status="pending",
            scheduled_at=notification.scheduled_at or datetime.utcnow()
        )
        db.add(queue_item)
        queue_items_created += 1
        send_email.delay(queue_item.id)

    if NotificationChannel.SMS.value in channels and user.phone:
        queue_item = MessageQueue(
            notification_id=notification.id,
            channel=NotificationChannel.SMS.value,
            recipient=user.phone,
            subject=notification.title,
            content=notification.message,
            priority=notification.priority,
            status="pending",
            scheduled_at=notification.scheduled_at or datetime.utcnow()
        )
        db.add(queue_item)
        queue_items_created += 1
        send_sms.delay(queue_item.id)

    if NotificationChannel.PUSH.value in channels:
        queue_item = MessageQueue(
            notification_id=notification.id,
            channel=NotificationChannel.PUSH.value,
            recipient=str(user.id),
            subject=notification.title,
            content=notification.message,
            priority=notification.priority,
            status="pending",
            scheduled_at=notification.scheduled_at or datetime.utcnow()
        )
        db.add(queue_item)
        queue_items_created += 1
        send_push.delay(queue_item.id)

    notification.sent_at = datetime.utcnow()
    db.commit()

    logger.info(f"通知渠道处理完成: notification_id={notification_id}, queue_items={queue_items_created}")
    return {
        "status": "success",
        "notification_id": notification_id,
        "queue_items_created": queue_items_created,
        "channels": channels
    }


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.batch_send_notifications")
def batch_send_notifications(self, notification_ids: List[int]):
    db = self.db

    results = []
    for notification_id in notification_ids:
        try:
            result = process_notification_channels.delay(notification_id)
            results.append({"notification_id": notification_id, "task_id": result.id})
        except Exception as e:
            results.append({"notification_id": notification_id, "error": str(e)})

    logger.info(f"批量发送通知任务已提交: count={len(notification_ids)}")
    return {"status": "success", "total": len(notification_ids), "results": results}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.retry_failed_messages")
def retry_failed_messages(self):
    db = self.db

    stmt = select(MessageQueue).where(
        and_(
            MessageQueue.status == "failed",
            MessageQueue.retry_count < MessageQueue.max_retries
        )
    ).order_by(MessageQueue.updated_at.asc())

    result = db.execute(stmt)
    failed_messages = result.scalars().all()

    retried_count = 0
    for msg in failed_messages:
        try:
            msg.status = "pending"
            msg.retry_count += 1

            if msg.channel == NotificationChannel.EMAIL.value:
                send_email.delay(msg.id)
            elif msg.channel == NotificationChannel.SMS.value:
                send_sms.delay(msg.id)
            elif msg.channel == NotificationChannel.PUSH.value:
                send_push.delay(msg.id)

            retried_count += 1
        except Exception as e:
            logger.error(f"重试消息失败: queue_id={msg.id}, error={str(e)}")
            continue

    db.commit()

    logger.info(f"重试失败消息任务完成: retried={retried_count}, total_failed={len(failed_messages)}")
    return {"status": "success", "retried_count": retried_count, "total_failed": len(failed_messages)}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.check_overdue_reminders")
def check_overdue_reminders(self):
    db = self.db
    now = datetime.utcnow()

    stmt = select(Case).where(
        and_(
            Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
            Case.deadline <= now + timedelta(days=7)
        )
    )
    result = db.execute(stmt)
    cases = result.scalars().all()

    notifications_created = 0
    for case in cases:
        if not case.deadline:
            continue

        days_left = (case.deadline - now).days
        days_overdue = max(0, -days_left)

        if days_left > 0 and days_left not in [7, 3, 1]:
            continue
        if days_overdue > 0 and days_overdue % 3 != 0:
            continue

        judge_name = ""
        if case.judge_id:
            judge = db.get(Judge, case.judge_id)
            if judge:
                user = db.get(User, judge.user_id)
                judge_name = user.full_name if user else ""

        reminder_level = "critical" if days_left < 0 else "warning" if days_left <= 3 else "info"

        data = OverdueReminderNotification(
            case_id=case.id,
            case_number=case.case_number,
            case_title=case.title,
            deadline=case.deadline,
            days_overdue=days_overdue,
            responsible_person=judge_name,
            reminder_level=reminder_level
        )

        from app.services.notification_service import NotificationService
        from sqlalchemy.ext.asyncio import AsyncSession

        import asyncio
        from app.core.database import AsyncSessionLocal

        async def create_notification():
            async with AsyncSessionLocal() as async_db:
                service = NotificationService(async_db)
                notifications = await service.notify_overdue_reminder(data)
                await async_db.commit()
                return len(notifications)

        try:
            count = asyncio.run(create_notification())
            notifications_created += count
        except Exception as e:
            logger.error(f"创建超期提醒失败: case_id={case.id}, error={str(e)}")
            continue

    logger.info(f"超期提醒检查完成: cases_checked={len(cases)}, notifications_created={notifications_created}")
    return {"status": "success", "cases_checked": len(cases), "notifications_created": notifications_created}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.check_hearing_reminders")
def check_hearing_reminders(self):
    db = self.db
    now = datetime.utcnow()
    check_window = now + timedelta(hours=24)

    stmt = select(Hearing).where(
        and_(
            Hearing.start_time >= now,
            Hearing.start_time <= check_window,
            Hearing.status == "scheduled"
        )
    )
    result = db.execute(stmt)
    hearings = result.scalars().all()

    notifications_created = 0
    for hearing in hearings:
        case = db.get(Case, hearing.case_id)
        if not case:
            continue

        from app.services.notification_service import NotificationService
        import asyncio
        from app.core.database import AsyncSessionLocal

        async def create_notification():
            async with AsyncSessionLocal() as async_db:
                service = NotificationService(async_db)
                notifications = await service.notify_hearing_reminder(hearing, 24)
                await async_db.commit()
                return len(notifications)

        try:
            count = asyncio.run(create_notification())
            notifications_created += count
        except Exception as e:
            logger.error(f"创建庭审提醒失败: hearing_id={hearing.id}, error={str(e)}")
            continue

    logger.info(f"庭审提醒检查完成: hearings_checked={len(hearings)}, notifications_created={notifications_created}")
    return {"status": "success", "hearings_checked": len(hearings), "notifications_created": notifications_created}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.clean_old_notifications")
def clean_old_notifications(self, days: int = 90):
    db = self.db
    cutoff_date = datetime.utcnow() - timedelta(days=days)

    stmt = select(func.count(Notification.id)).where(
        and_(
            Notification.created_at < cutoff_date,
            Notification.is_read == True
        )
    )
    result = db.execute(stmt)
    count_to_delete = result.scalar() or 0

    delete_stmt = delete(Notification).where(
        and_(
            Notification.created_at < cutoff_date,
            Notification.is_read == True
        )
    )
    db.execute(delete_stmt)

    queue_stmt = delete(MessageQueue).where(
        and_(
            MessageQueue.created_at < cutoff_date,
            MessageQueue.status.in_(["sent", "failed"])
        )
    )
    db.execute(queue_stmt)

    db.commit()

    logger.info(f"清理旧通知完成: deleted_notifications={count_to_delete}")
    return {"status": "success", "deleted_notifications": count_to_delete, "cutoff_date": cutoff_date.isoformat()}


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.notify_case_status_change_async")
def notify_case_status_change_async(self, data_dict: Dict[str, Any], changed_by_id: Optional[int] = None):
    from app.services.notification_service import NotificationService
    import asyncio
    from app.core.database import AsyncSessionLocal

    async def process():
        async with AsyncSessionLocal() as db:
            service = NotificationService(db)
            data = CaseStatusChangeNotification(**data_dict)
            notifications = await service.notify_case_status_change(data, changed_by_id)
            await db.commit()

            for notification in notifications:
                if notification.channels:
                    process_notification_channels.delay(notification.id)

            return len(notifications)

    try:
        count = asyncio.run(process())
        logger.info(f"案件状态变更通知已发送: count={count}")
        return {"status": "success", "notifications_count": count}
    except Exception as e:
        logger.error(f"案件状态变更通知发送失败: error={str(e)}")
        raise self.retry(exc=e, countdown=_get_retry_delay(self.request.retries))


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.notify_case_assigned_async")
def notify_case_assigned_async(self, data_dict: Dict[str, Any], assigned_by_id: Optional[int] = None):
    from app.services.notification_service import NotificationService
    import asyncio
    from app.core.database import AsyncSessionLocal

    async def process():
        async with AsyncSessionLocal() as db:
            service = NotificationService(db)
            data = CaseAssignedNotification(**data_dict)
            notifications = await service.notify_case_assigned(data, assigned_by_id)
            await db.commit()

            for notification in notifications:
                if notification.channels:
                    process_notification_channels.delay(notification.id)

            return len(notifications)

    try:
        count = asyncio.run(process())
        logger.info(f"案件分配通知已发送: count={count}")
        return {"status": "success", "notifications_count": count}
    except Exception as e:
        logger.error(f"案件分配通知发送失败: error={str(e)}")
        raise self.retry(exc=e, countdown=_get_retry_delay(self.request.retries))


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.notify_evidence_review_async")
def notify_evidence_review_async(self, data_dict: Dict[str, Any], submitter_id: int):
    from app.services.notification_service import NotificationService
    import asyncio
    from app.core.database import AsyncSessionLocal

    async def process():
        async with AsyncSessionLocal() as db:
            service = NotificationService(db)
            data = EvidenceReviewNotification(**data_dict)
            notifications = await service.notify_evidence_review(data, submitter_id)
            await db.commit()

            for notification in notifications:
                if notification.channels:
                    process_notification_channels.delay(notification.id)

            return len(notifications)

    try:
        count = asyncio.run(process())
        logger.info(f"证据审核通知已发送: count={count}")
        return {"status": "success", "notifications_count": count}
    except Exception as e:
        logger.error(f"证据审核通知发送失败: error={str(e)}")
        raise self.retry(exc=e, countdown=_get_retry_delay(self.request.retries))


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.notify_hearing_scheduled_async")
def notify_hearing_scheduled_async(self, data_dict: Dict[str, Any]):
    from app.services.notification_service import NotificationService
    import asyncio
    from app.core.database import AsyncSessionLocal

    async def process():
        async with AsyncSessionLocal() as db:
            service = NotificationService(db)
            data = HearingScheduledNotification(**data_dict)
            notifications = await service.notify_hearing_scheduled(data)
            await db.commit()

            for notification in notifications:
                if notification.channels:
                    process_notification_channels.delay(notification.id)

            return len(notifications)

    try:
        count = asyncio.run(process())
        logger.info(f"庭审排期通知已发送: count={count}")
        return {"status": "success", "notifications_count": count}
    except Exception as e:
        logger.error(f"庭审排期通知发送失败: error={str(e)}")
        raise self.retry(exc=e, countdown=_get_retry_delay(self.request.retries))


@celery_app.task(base=DatabaseTask, bind=True, name="app.tasks.notification_tasks.notify_risk_alert_async")
def notify_risk_alert_async(self, data_dict: Dict[str, Any]):
    from app.services.notification_service import NotificationService
    import asyncio
    from app.core.database import AsyncSessionLocal

    async def process():
        async with AsyncSessionLocal() as db:
            service = NotificationService(db)
            data = RiskAlertNotification(**data_dict)
            notifications = await service.notify_risk_alert(data)
            await db.commit()

            for notification in notifications:
                if notification.channels:
                    process_notification_channels.delay(notification.id)

            return len(notifications)

    try:
        count = asyncio.run(process())
        logger.info(f"风险预警通知已发送: count={count}")
        return {"status": "success", "notifications_count": count}
    except Exception as e:
        logger.error(f"风险预警通知发送失败: error={str(e)}")
        raise self.retry(exc=e, countdown=_get_retry_delay(self.request.retries))
