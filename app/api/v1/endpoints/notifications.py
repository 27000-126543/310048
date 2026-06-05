from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.user import User
from app.models.notification import NotificationType, NotificationChannel, NotificationPriority
from app.schemas.notification import (
    NotificationResponse, NotificationListResponse,
    NotificationSendRequest, NotificationBatchSendRequest,
    NotificationMarkReadRequest,
    PushSubscriptionCreate, PushSubscriptionUpdate, PushSubscriptionResponse,
    NotificationTemplateCreate, NotificationTemplateUpdate, NotificationTemplateResponse,
    CaseStatusChangeNotification, CaseAssignedNotification,
    EvidenceReviewNotification, HearingScheduledNotification,
    OverdueReminderNotification, RiskAlertNotification
)
from app.services.notification_service import NotificationService
from app.tasks.notification_tasks import (
    process_notification_channels, batch_send_notifications,
    notify_case_status_change_async, notify_case_assigned_async,
    notify_evidence_review_async, notify_hearing_scheduled_async,
    notify_risk_alert_async
)

router = APIRouter(prefix="/notifications", tags=["notifications"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


async def get_notification_service(db: AsyncSession = Depends(get_db)) -> NotificationService:
    return NotificationService(db)


@router.get("", response_model=NotificationListResponse)
async def get_notifications(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    is_read: Optional[bool] = Query(None, description="是否已读"),
    notification_type: Optional[NotificationType] = Query(None, description="通知类型"),
    priority: Optional[NotificationPriority] = Query(None, description="优先级"),
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    skip = (page - 1) * page_size
    total, unread_count, items = await service.get_user_notifications(
        user_id=current_user.id,
        skip=skip,
        limit=page_size,
        is_read=is_read,
        notification_type=notification_type,
        priority=priority
    )

    response_items = [NotificationResponse.model_validate(item) for item in items]

    return NotificationListResponse(
        total=total,
        page=page,
        page_size=page_size,
        unread_count=unread_count,
        items=response_items
    )


@router.get("/unread/count")
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    _, unread_count, _ = await service.get_user_notifications(
        user_id=current_user.id,
        is_read=False
    )
    return {"unread_count": unread_count}


@router.get("/{notification_id}", response_model=NotificationResponse)
async def get_notification_detail(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    notification = await service.get_notification_detail(notification_id, current_user.id)
    if not notification:
        raise HTTPException(status_code=404, detail="通知不存在")

    if not notification.is_read:
        await service.mark_as_read(notification_id, current_user.id)
        notification = await service.get_notification_detail(notification_id, current_user.id)

    return NotificationResponse.model_validate(notification)


@router.put("/{notification_id}/read", response_model=NotificationResponse)
async def mark_notification_as_read(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    notification = await service.mark_as_read(notification_id, current_user.id)
    if not notification:
        raise HTTPException(status_code=404, detail="通知不存在")
    return NotificationResponse.model_validate(notification)


@router.put("/batch/read")
async def mark_batch_as_read(
    request: NotificationMarkReadRequest,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    count = await service.mark_batch_as_read(request.notification_ids, current_user.id)
    return {"marked_count": count}


@router.put("/all/read")
async def mark_all_as_read(
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    count = await service.mark_all_as_read(current_user.id)
    return {"marked_count": count}


@router.post("/send", status_code=status.HTTP_202_ACCEPTED)
async def send_notification(
    request: NotificationSendRequest,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    try:
        if request.template_code:
            notifications = await service.send_notification_from_template(
                template_code=request.template_code,
                user_ids=request.user_ids,
                variables=request.variables or {},
                case_id=request.case_id,
                hearing_id=request.hearing_id,
                execution_task_id=request.execution_task_id,
                evidence_id=request.evidence_id,
                action_url=request.action_url,
                action_text=request.action_text,
                channels=request.channels,
                scheduled_at=request.scheduled_at,
                sender_id=request.sender_id or current_user.id
            )
        else:
            if not request.title or not request.message:
                raise HTTPException(status_code=400, detail="不使用模板时，标题和内容为必填")

            notifications = []
            for user_id in request.user_ids:
                notification = await service.create_notification(
                    user_id=user_id,
                    notification_type=request.notification_type,
                    title=request.title,
                    message=request.message,
                    priority=request.priority,
                    case_id=request.case_id,
                    hearing_id=request.hearing_id,
                    execution_task_id=request.execution_task_id,
                    evidence_id=request.evidence_id,
                    data=request.variables,
                    action_url=request.action_url,
                    action_text=request.action_text,
                    channels=request.channels,
                    scheduled_at=request.scheduled_at,
                    sender_id=request.sender_id or current_user.id
                )
                notifications.append(notification)

        await db.commit()

        for notification in notifications:
            if notification.channels:
                process_notification_channels.delay(notification.id)

        return {
            "status": "accepted",
            "notification_ids": [n.id for n in notifications],
            "count": len(notifications)
        }
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"发送通知失败: {str(e)}")


@router.post("/batch-send", status_code=status.HTTP_202_ACCEPTED)
async def batch_send_notifications(
    request: NotificationBatchSendRequest,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    try:
        all_notification_ids = []

        for send_request in request.requests:
            if send_request.template_code:
                notifications = await service.send_notification_from_template(
                    template_code=send_request.template_code,
                    user_ids=send_request.user_ids,
                    variables=send_request.variables or {},
                    case_id=send_request.case_id,
                    hearing_id=send_request.hearing_id,
                    execution_task_id=send_request.execution_task_id,
                    evidence_id=send_request.evidence_id,
                    action_url=send_request.action_url,
                    action_text=send_request.action_text,
                    channels=send_request.channels,
                    scheduled_at=send_request.scheduled_at,
                    sender_id=send_request.sender_id or current_user.id
                )
            else:
                if not send_request.title or not send_request.message:
                    raise HTTPException(status_code=400, detail="不使用模板时，标题和内容为必填")

                notifications = []
                for user_id in send_request.user_ids:
                    notification = await service.create_notification(
                        user_id=user_id,
                        notification_type=send_request.notification_type,
                        title=send_request.title,
                        message=send_request.message,
                        priority=send_request.priority,
                        case_id=send_request.case_id,
                        hearing_id=send_request.hearing_id,
                        execution_task_id=send_request.execution_task_id,
                        evidence_id=send_request.evidence_id,
                        data=send_request.variables,
                        action_url=send_request.action_url,
                        action_text=send_request.action_text,
                        channels=send_request.channels,
                        scheduled_at=send_request.scheduled_at,
                        sender_id=send_request.sender_id or current_user.id
                    )
                    notifications.append(notification)

            all_notification_ids.extend([n.id for n in notifications])

        await db.commit()

        batch_send_notifications.delay(all_notification_ids)

        return {
            "status": "accepted",
            "notification_ids": all_notification_ids,
            "total_count": len(all_notification_ids)
        }
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"批量发送通知失败: {str(e)}")


@router.post("/case-status-change", status_code=status.HTTP_202_ACCEPTED)
async def trigger_case_status_change_notification(
    data: CaseStatusChangeNotification,
    current_user: User = Depends(get_current_user)
):
    notify_case_status_change_async.delay(data.model_dump(), current_user.id)
    return {"status": "accepted", "message": "案件状态变更通知已提交发送"}


@router.post("/case-assigned", status_code=status.HTTP_202_ACCEPTED)
async def trigger_case_assigned_notification(
    data: CaseAssignedNotification,
    current_user: User = Depends(get_current_user)
):
    notify_case_assigned_async.delay(data.model_dump(), current_user.id)
    return {"status": "accepted", "message": "案件分配通知已提交发送"}


@router.post("/evidence-review", status_code=status.HTTP_202_ACCEPTED)
async def trigger_evidence_review_notification(
    data: EvidenceReviewNotification,
    submitter_id: int = Query(..., description="提交人用户ID"),
    current_user: User = Depends(get_current_user)
):
    notify_evidence_review_async.delay(data.model_dump(), submitter_id)
    return {"status": "accepted", "message": "证据审核通知已提交发送"}


@router.post("/hearing-scheduled", status_code=status.HTTP_202_ACCEPTED)
async def trigger_hearing_scheduled_notification(
    data: HearingScheduledNotification,
    current_user: User = Depends(get_current_user)
):
    notify_hearing_scheduled_async.delay(data.model_dump())
    return {"status": "accepted", "message": "庭审排期通知已提交发送"}


@router.post("/overdue-reminder", status_code=status.HTTP_202_ACCEPTED)
async def trigger_overdue_reminder_notification(
    data: OverdueReminderNotification,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    notifications = await service.notify_overdue_reminder(data)
    await db.commit()

    for notification in notifications:
        if notification.channels:
            process_notification_channels.delay(notification.id)

    return {
        "status": "accepted",
        "message": "超期提醒通知已提交发送",
        "notification_count": len(notifications)
    }


@router.post("/risk-alert", status_code=status.HTTP_202_ACCEPTED)
async def trigger_risk_alert_notification(
    data: RiskAlertNotification,
    current_user: User = Depends(get_current_user)
):
    notify_risk_alert_async.delay(data.model_dump())
    return {"status": "accepted", "message": "风险预警通知已提交发送"}


@router.get("/push/subscriptions", response_model=List[PushSubscriptionResponse])
async def get_push_subscriptions(
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service)
):
    subscriptions = await service.get_user_push_subscriptions(current_user.id)
    return [PushSubscriptionResponse.model_validate(sub) for sub in subscriptions]


@router.post("/push/subscriptions", response_model=PushSubscriptionResponse, status_code=201)
async def create_push_subscription(
    request: PushSubscriptionCreate,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    try:
        subscription = await service.create_push_subscription(current_user.id, request)
        await db.commit()
        await db.refresh(subscription)
        return PushSubscriptionResponse.model_validate(subscription)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建推送订阅失败: {str(e)}")


@router.put("/push/subscriptions/{subscription_id}", response_model=PushSubscriptionResponse)
async def update_push_subscription(
    subscription_id: int,
    request: PushSubscriptionUpdate,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    subscription = await service.update_push_subscription(subscription_id, current_user.id, request)
    if not subscription:
        raise HTTPException(status_code=404, detail="推送订阅不存在")

    await db.commit()
    await db.refresh(subscription)
    return PushSubscriptionResponse.model_validate(subscription)


@router.delete("/push/subscriptions/{subscription_id}", status_code=204)
async def delete_push_subscription(
    subscription_id: int,
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    success = await service.delete_push_subscription(subscription_id, current_user.id)
    if not success:
        raise HTTPException(status_code=404, detail="推送订阅不存在")

    await db.commit()


@router.get("/templates", response_model=List[NotificationTemplateResponse])
async def list_templates(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    notification_type: Optional[NotificationType] = Query(None, description="通知类型"),
    channel: Optional[NotificationChannel] = Query(None, description="推送渠道"),
    is_active: Optional[bool] = Query(None, description="是否启用"),
    service: NotificationService = Depends(get_notification_service)
):
    skip = (page - 1) * page_size
    _, templates = await service.list_templates(
        skip=skip,
        limit=page_size,
        notification_type=notification_type,
        channel=channel,
        is_active=is_active
    )
    return [NotificationTemplateResponse.model_validate(t) for t in templates]


@router.post("/templates", response_model=NotificationTemplateResponse, status_code=201)
async def create_template(
    request: NotificationTemplateCreate,
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    try:
        template = await service.create_template(request)
        await db.commit()
        await db.refresh(template)
        return NotificationTemplateResponse.model_validate(template)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建模板失败: {str(e)}")


@router.put("/templates/{template_id}", response_model=NotificationTemplateResponse)
async def update_template(
    template_id: int,
    request: NotificationTemplateUpdate,
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    template = await service.update_template(template_id, request)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")

    await db.commit()
    await db.refresh(template)
    return NotificationTemplateResponse.model_validate(template)


@router.post("/templates/init", status_code=201)
async def init_default_templates(
    service: NotificationService = Depends(get_notification_service),
    db: AsyncSession = Depends(get_db)
):
    try:
        await service.init_default_templates()
        await db.commit()
        return {"status": "success", "message": "默认模板已初始化"}
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"初始化模板失败: {str(e)}")
