from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, update, delete
import re
import logging

from app.models.notification import (
    Notification, PushSubscription, NotificationTemplate, MessageQueue,
    NotificationType, NotificationChannel, NotificationPriority
)
from app.models.case import Case, CaseStatus
from app.models.user import User, Judge, Role, UserRole
from app.models.evidence import Evidence
from app.models.hearing import Hearing
from app.schemas.notification import (
    NotificationCreate, NotificationSendRequest, NotificationTemplateCreate,
    NotificationTemplateUpdate, PushSubscriptionCreate, PushSubscriptionUpdate,
    CaseStatusChangeNotification, CaseAssignedNotification, EvidenceReviewNotification,
    HearingScheduledNotification, OverdueReminderNotification, RiskAlertNotification
)
from app.websocket.manager import ws_manager

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATES = {
    "case_status_change": {
        "notification_type": NotificationType.CASE_STATUS,
        "channel": NotificationChannel.IN_APP,
        "title_template": "案件状态变更：{{case_number}}",
        "content_template": "您的案件【{{case_title}}】（{{case_number}}）状态已从{{old_status}}变更为{{new_status}}。{% if remarks %}备注：{{remarks}}{% endif %}",
        "variables": ["case_id", "case_number", "case_title", "old_status", "new_status", "changed_by", "changed_at", "remarks"],
        "priority": NotificationPriority.NORMAL,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.EMAIL]
    },
    "case_assigned": {
        "notification_type": NotificationType.CASE_ASSIGNED,
        "channel": NotificationChannel.IN_APP,
        "title_template": "案件已分配：{{case_number}}",
        "content_template": "案件【{{case_title}}】（{{case_number}}）已分配给{{judge_name}}法官{% if department %}（{{department}}）{% endif %}。",
        "variables": ["case_id", "case_number", "case_title", "judge_id", "judge_name", "department", "assigned_at"],
        "priority": NotificationPriority.HIGH,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.EMAIL, NotificationChannel.PUSH]
    },
    "evidence_review": {
        "notification_type": NotificationType.EVIDENCE_REVIEW,
        "channel": NotificationChannel.IN_APP,
        "title_template": "证据审核结果：{{evidence_name}}",
        "content_template": "您提交的证据【{{evidence_name}}】（案件：{{case_number}}）审核结果为{{review_result}}。{% if rejection_reason %}驳回理由：{{rejection_reason}}{% endif %}",
        "variables": ["evidence_id", "case_id", "case_number", "evidence_name", "review_result", "reviewed_by", "reviewed_at", "rejection_reason"],
        "priority": NotificationPriority.NORMAL,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET]
    },
    "hearing_scheduled": {
        "notification_type": NotificationType.HEARING_SCHEDULED,
        "channel": NotificationChannel.IN_APP,
        "title_template": "庭审排期确认：{{case_number}}",
        "content_template": "案件【{{case_title}}】（{{case_number}}）的{{hearing_type}}已排期。时间：{{start_time}}{% if courtroom %}，地点：{{courtroom}}{% endif %}{% if judge_name %}，主审法官：{{judge_name}}{% endif %}。",
        "variables": ["hearing_id", "case_id", "case_number", "case_title", "hearing_type", "courtroom", "start_time", "end_time", "judge_name", "participants"],
        "priority": NotificationPriority.HIGH,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.EMAIL, NotificationChannel.PUSH]
    },
    "deadline_reminder": {
        "notification_type": NotificationType.DEADLINE_REMINDER,
        "channel": NotificationChannel.IN_APP,
        "title_template": "案件临期提醒：{{case_number}}",
        "content_template": "案件【{{case_title}}】（{{case_number}}）将在{{days_left}}天后到期。请抓紧时间处理！截止日期：{{deadline}}",
        "variables": ["case_id", "case_number", "case_title", "deadline", "days_left", "responsible_person"],
        "priority": NotificationPriority.URGENT,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.PUSH]
    },
    "overdue_reminder": {
        "notification_type": NotificationType.EXECUTION_OVERDUE,
        "channel": NotificationChannel.IN_APP,
        "title_template": "案件超期警告：{{case_number}}",
        "content_template": "案件【{{case_title}}】（{{case_number}}）已超期{{days_overdue}}天！请立即处理。截止日期：{{deadline}}，责任人：{{responsible_person}}",
        "variables": ["case_id", "case_number", "case_title", "deadline", "days_overdue", "responsible_person", "reminder_level"],
        "priority": NotificationPriority.URGENT,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.EMAIL, NotificationChannel.PUSH]
    },
    "risk_alert": {
        "notification_type": NotificationType.RISK_ALERT,
        "channel": NotificationChannel.IN_APP,
        "title_template": "风险预警：{{alert_type}}",
        "content_template": "{{message}}{% if suggestions %}\n处理建议：\n{% for suggestion in suggestions %}{{loop.index}}. {{suggestion}}\n{% endfor %}{% endif %}",
        "variables": ["alert_id", "case_id", "case_number", "alert_type", "alert_level", "title", "message", "suggestions", "created_at"],
        "priority": NotificationPriority.URGENT,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.EMAIL]
    },
    "hearing_reminder": {
        "notification_type": NotificationType.HEARING_REMINDER,
        "channel": NotificationChannel.IN_APP,
        "title_template": "开庭提醒：{{case_number}}",
        "content_template": "您有一个庭审即将开始！案件【{{case_title}}】（{{case_number}}）的{{hearing_type}}将于{{start_time}}在{{courtroom}}开庭。请准时参加。",
        "variables": ["hearing_id", "case_id", "case_number", "case_title", "hearing_type", "courtroom", "start_time"],
        "priority": NotificationPriority.HIGH,
        "enabled_channels": [NotificationChannel.IN_APP, NotificationChannel.WEBSOCKET, NotificationChannel.SMS, NotificationChannel.PUSH]
    }
}


class NotificationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _render_template(self, template_str: str, variables: Dict[str, Any]) -> str:
        def replace_var(match):
            key = match.group(1)
            value = variables.get(key, "")
            if isinstance(value, datetime):
                return value.strftime("%Y-%m-%d %H:%M:%S")
            return str(value)

        result = re.sub(r'\{\{(\w+)\}\}', replace_var, template_str)
        
        def eval_if(match):
            condition = match.group(1).strip()
            content = match.group(2)
            var_name = condition.split()[0]
            if variables.get(var_name):
                inner = re.sub(r'\{\{(\w+)\}\}', replace_var, content)
                return inner
            return ""
        
        result = re.sub(r'\{%\s*if\s+(\w+)\s*%\}(.*?)\{%\s*endif\s*%\}', eval_if, result, flags=re.DOTALL)
        
        def eval_for(match):
            var_name = match.group(1)
            item_var = match.group(2)
            content = match.group(3)
            items = variables.get(var_name, [])
            if not isinstance(items, list):
                return ""
            result_parts = []
            for i, item in enumerate(items, 1):
                loop_vars = {item_var: item, "loop": {"index": i}}
                def replace_inner(m):
                    k = m.group(1)
                    if k.startswith("loop."):
                        return str(loop_vars["loop"].get(k.split(".")[1], ""))
                    return str(loop_vars.get(k, variables.get(k, "")))
                part = re.sub(r'\{\{(\w+(?:\.\w+)*)\}\}', replace_inner, content)
                result_parts.append(part)
            return "".join(result_parts)
        
        result = re.sub(r'\{%\s*for\s+(\w+)\s+in\s+(\w+)\s*%\}(.*?)\{%\s*endfor\s*%\}', eval_for, result, flags=re.DOTALL)
        
        return result

    async def init_default_templates(self):
        for code, template_data in DEFAULT_TEMPLATES.items():
            stmt = select(NotificationTemplate).where(NotificationTemplate.template_code == code)
            result = await self.db.execute(stmt)
            existing = result.scalar_one_or_none()
            
            if not existing:
                template = NotificationTemplate(
                    template_code=code,
                    notification_type=template_data["notification_type"].value,
                    channel=template_data["channel"].value,
                    title_template=template_data["title_template"],
                    content_template=template_data["content_template"],
                    variables=template_data["variables"],
                    priority=template_data["priority"].value,
                    enabled_channels=[c.value for c in template_data["enabled_channels"]],
                    is_active=True
                )
                self.db.add(template)
                logger.info(f"已创建默认模板: {code}")
        
        await self.db.flush()

    async def get_template(self, template_code: str) -> Optional[NotificationTemplate]:
        stmt = select(NotificationTemplate).where(
            and_(NotificationTemplate.template_code == template_code, NotificationTemplate.is_active == True)
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_templates(
        self,
        skip: int = 0,
        limit: int = 50,
        notification_type: Optional[NotificationType] = None,
        channel: Optional[NotificationChannel] = None,
        is_active: Optional[bool] = None
    ) -> Tuple[int, List[NotificationTemplate]]:
        stmt = select(NotificationTemplate)
        conditions = []
        
        if notification_type:
            conditions.append(NotificationTemplate.notification_type == notification_type.value)
        if channel:
            conditions.append(NotificationTemplate.channel == channel.value)
        if is_active is not None:
            conditions.append(NotificationTemplate.is_active == is_active)
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0
        
        stmt = stmt.order_by(NotificationTemplate.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()
        
        return total, items

    async def create_template(self, request: NotificationTemplateCreate) -> NotificationTemplate:
        template = NotificationTemplate(
            template_code=request.template_code,
            notification_type=request.notification_type.value,
            channel=request.channel.value,
            language=request.language,
            title_template=request.title_template,
            content_template=request.content_template,
            variables=request.variables,
            priority=request.priority.value,
            enabled_channels=[c.value for c in request.enabled_channels] if request.enabled_channels else None,
            is_active=request.is_active
        )
        self.db.add(template)
        await self.db.flush()
        await self.db.refresh(template)
        return template

    async def update_template(self, template_id: int, request: NotificationTemplateUpdate) -> Optional[NotificationTemplate]:
        template = await self.db.get(NotificationTemplate, template_id)
        if not template:
            return None
        
        if request.title_template is not None:
            template.title_template = request.title_template
        if request.content_template is not None:
            template.content_template = request.content_template
        if request.variables is not None:
            template.variables = request.variables
        if request.priority is not None:
            template.priority = request.priority.value
        if request.enabled_channels is not None:
            template.enabled_channels = [c.value for c in request.enabled_channels]
        if request.is_active is not None:
            template.is_active = request.is_active
        
        template.updated_at = datetime.utcnow()
        await self.db.flush()
        await self.db.refresh(template)
        return template

    async def get_case_recipients(self, case: Case, include_judge: bool = True, include_parties: bool = True) -> List[int]:
        recipient_ids = []
        
        if include_judge and case.judge_id:
            judge_stmt = select(Judge).where(Judge.id == case.judge_id)
            judge_result = await self.db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()
            if judge and judge.user_id:
                recipient_ids.append(judge.user_id)
        
        if include_parties:
            recipient_ids.append(case.created_by)
            
            for party_list in [case.plaintiff, case.defendant, case.third_parties or []]:
                for party in party_list or []:
                    phone = party.get("phone")
                    email = party.get("email")
                    if phone or email:
                        user_stmt = select(User.id).where(
                            or_(User.phone == phone, User.email == email)
                        )
                        user_result = await self.db.execute(user_stmt)
                        user_id = user_result.scalar_one_or_none()
                        if user_id:
                            recipient_ids.append(user_id)
            
            for attorney in case.attorneys or []:
                phone = attorney.get("phone")
                if phone:
                    user_stmt = select(User.id).where(User.phone == phone)
                    user_result = await self.db.execute(user_stmt)
                    user_id = user_result.scalar_one_or_none()
                    if user_id:
                        recipient_ids.append(user_id)
        
        return list(set(recipient_ids))

    async def get_hearing_recipients(self, hearing: Hearing) -> List[int]:
        case = await self.db.get(Case, hearing.case_id)
        if not case:
            return []
        
        recipient_ids = await self.get_case_recipients(case, include_judge=True, include_parties=True)
        
        if hearing.participants:
            for participant in hearing.participants:
                name = participant.get("name")
                phone = participant.get("phone")
                if phone:
                    user_stmt = select(User.id).where(
                        or_(User.phone == phone, User.full_name == name)
                    )
                    user_result = await self.db.execute(user_stmt)
                    user_id = user_result.scalar_one_or_none()
                    if user_id and user_id not in recipient_ids:
                        recipient_ids.append(user_id)
        
        return list(set(recipient_ids))

    async def get_admin_recipients(self) -> List[int]:
        stmt = (
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                and_(
                    Role.name.in_(["admin", "court_leader", "department_head"]),
                    User.is_active == True
                )
            )
        )
        result = await self.db.execute(stmt)
        return list(set(result.scalars().all()))

    async def create_notification(
        self,
        user_id: int,
        notification_type: NotificationType,
        title: str,
        message: str,
        priority: NotificationPriority = NotificationPriority.NORMAL,
        case_id: Optional[int] = None,
        hearing_id: Optional[int] = None,
        execution_task_id: Optional[int] = None,
        evidence_id: Optional[int] = None,
        data: Optional[Dict[str, Any]] = None,
        action_url: Optional[str] = None,
        action_text: Optional[str] = None,
        channels: Optional[List[NotificationChannel]] = None,
        scheduled_at: Optional[datetime] = None,
        sender_id: Optional[int] = None,
        sender_name: Optional[str] = None
    ) -> Notification:
        notification = Notification(
            user_id=user_id,
            notification_type=notification_type.value,
            priority=priority.value,
            title=title,
            message=message,
            case_id=case_id,
            hearing_id=hearing_id,
            execution_task_id=execution_task_id,
            evidence_id=evidence_id,
            data=data,
            action_url=action_url,
            action_text=action_text,
            channels=[c.value for c in channels] if channels else None,
            scheduled_at=scheduled_at or datetime.utcnow(),
            sender_id=sender_id,
            sender_name=sender_name,
            sent_channels=[],
            failed_channels=[]
        )
        self.db.add(notification)
        await self.db.flush()
        await self.db.refresh(notification)
        return notification

    async def send_notification_from_template(
        self,
        template_code: str,
        user_ids: List[int],
        variables: Dict[str, Any],
        case_id: Optional[int] = None,
        hearing_id: Optional[int] = None,
        execution_task_id: Optional[int] = None,
        evidence_id: Optional[int] = None,
        action_url: Optional[str] = None,
        action_text: Optional[str] = None,
        channels: Optional[List[NotificationChannel]] = None,
        scheduled_at: Optional[datetime] = None,
        sender_id: Optional[int] = None,
        sender_name: Optional[str] = None
    ) -> List[Notification]:
        template = await self.get_template(template_code)
        if not template:
            raise ValueError(f"模板不存在: {template_code}")
        
        title = self._render_template(template.title_template, variables)
        message = self._render_template(template.content_template, variables)
        
        if not channels:
            channels = [NotificationChannel(c) for c in (template.enabled_channels or [])]
        
        priority = NotificationPriority(template.priority)
        notification_type = NotificationType(template.notification_type)
        
        notifications = []
        for user_id in user_ids:
            notification = await self.create_notification(
                user_id=user_id,
                notification_type=notification_type,
                title=title,
                message=message,
                priority=priority,
                case_id=case_id,
                hearing_id=hearing_id,
                execution_task_id=execution_task_id,
                evidence_id=evidence_id,
                data=variables,
                action_url=action_url,
                action_text=action_text,
                channels=channels,
                scheduled_at=scheduled_at,
                sender_id=sender_id,
                sender_name=sender_name
            )
            notifications.append(notification)
        
        return notifications

    async def notify_case_status_change(self, data: CaseStatusChangeNotification, changed_by_id: Optional[int] = None) -> List[Notification]:
        case = await self.db.get(Case, data.case_id)
        if not case:
            return []
        
        recipient_ids = await self.get_case_recipients(case, include_judge=True, include_parties=True)
        
        variables = data.model_dump()
        notifications = await self.send_notification_from_template(
            template_code="case_status_change",
            user_ids=recipient_ids,
            variables=variables,
            case_id=data.case_id,
            action_url=f"/cases/{data.case_id}",
            action_text="查看详情",
            sender_id=changed_by_id,
            sender_name=data.changed_by
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def notify_case_assigned(self, data: CaseAssignedNotification, assigned_by_id: Optional[int] = None) -> List[Notification]:
        case = await self.db.get(Case, data.case_id)
        if not case:
            return []
        
        recipient_ids = await self.get_case_recipients(case, include_judge=True, include_parties=True)
        
        variables = data.model_dump()
        notifications = await self.send_notification_from_template(
            template_code="case_assigned",
            user_ids=recipient_ids,
            variables=variables,
            case_id=data.case_id,
            action_url=f"/cases/{data.case_id}",
            action_text="查看详情",
            sender_id=assigned_by_id
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def notify_evidence_review(self, data: EvidenceReviewNotification, submitter_id: int) -> List[Notification]:
        recipient_ids = [submitter_id]
        
        variables = data.model_dump()
        notifications = await self.send_notification_from_template(
            template_code="evidence_review",
            user_ids=recipient_ids,
            variables=variables,
            case_id=data.case_id,
            evidence_id=data.evidence_id,
            action_url=f"/evidences/{data.evidence_id}",
            action_text="查看详情"
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def notify_hearing_scheduled(self, data: HearingScheduledNotification) -> List[Notification]:
        hearing = await self.db.get(Hearing, data.hearing_id)
        if not hearing:
            return []
        
        recipient_ids = await self.get_hearing_recipients(hearing)
        
        variables = data.model_dump()
        notifications = await self.send_notification_from_template(
            template_code="hearing_scheduled",
            user_ids=recipient_ids,
            variables=variables,
            case_id=data.case_id,
            hearing_id=data.hearing_id,
            action_url=f"/hearings/{data.hearing_id}",
            action_text="查看详情"
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def notify_overdue_reminder(self, data: OverdueReminderNotification) -> List[Notification]:
        case = await self.db.get(Case, data.case_id)
        if not case:
            return []
        
        recipient_ids = []
        if case.judge_id:
            judge_stmt = select(Judge).where(Judge.id == case.judge_id)
            judge_result = await self.db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()
            if judge and judge.user_id:
                recipient_ids.append(judge.user_id)
        
        admin_ids = await self.get_admin_recipients()
        recipient_ids.extend(admin_ids)
        recipient_ids = list(set(recipient_ids))
        
        template_code = "overdue_reminder" if data.days_overdue > 0 else "deadline_reminder"
        
        variables = data.model_dump()
        notifications = await self.send_notification_from_template(
            template_code=template_code,
            user_ids=recipient_ids,
            variables=variables,
            case_id=data.case_id,
            action_url=f"/cases/{data.case_id}",
            action_text="立即处理"
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def notify_risk_alert(self, data: RiskAlertNotification) -> List[Notification]:
        recipient_ids = await self.get_admin_recipients()
        
        if data.case_id:
            case = await self.db.get(Case, data.case_id)
            if case and case.judge_id:
                judge_stmt = select(Judge).where(Judge.id == case.judge_id)
                judge_result = await self.db.execute(judge_stmt)
                judge = judge_result.scalar_one_or_none()
                if judge and judge.user_id:
                    recipient_ids.append(judge.user_id)
        
        recipient_ids = list(set(recipient_ids))
        
        variables = data.model_dump()
        notifications = await self.send_notification_from_template(
            template_code="risk_alert",
            user_ids=recipient_ids,
            variables=variables,
            case_id=data.case_id,
            action_url=f"/risks/{data.alert_id}" if data.alert_id else None,
            action_text="查看详情"
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def notify_hearing_reminder(self, hearing: Hearing, hours_before: int = 24) -> List[Notification]:
        case = await self.db.get(Case, hearing.case_id)
        if not case:
            return []
        
        recipient_ids = await self.get_hearing_recipients(hearing)
        
        variables = {
            "hearing_id": hearing.id,
            "case_id": hearing.case_id,
            "case_number": case.case_number,
            "case_title": case.title,
            "hearing_type": hearing.hearing_type,
            "courtroom": hearing.courtroom,
            "start_time": hearing.start_time
        }
        
        notifications = await self.send_notification_from_template(
            template_code="hearing_reminder",
            user_ids=recipient_ids,
            variables=variables,
            case_id=hearing.case_id,
            hearing_id=hearing.id,
            action_url=f"/hearings/{hearing.id}",
            action_text="查看详情"
        )
        
        for notification in notifications:
            await self._send_websocket_notification(notification)
        
        return notifications

    async def _send_websocket_notification(self, notification: Notification):
        try:
            await ws_manager.send_notification(
                user_id=notification.user_id,
                notification={
                    "id": notification.id,
                    "type": notification.notification_type,
                    "priority": notification.priority,
                    "title": notification.title,
                    "message": notification.message,
                    "case_id": notification.case_id,
                    "action_url": notification.action_url,
                    "created_at": notification.created_at.isoformat() if notification.created_at else None
                }
            )
            
            if notification.sent_channels is None:
                notification.sent_channels = []
            if NotificationChannel.WEBSOCKET.value not in notification.sent_channels:
                notification.sent_channels.append(NotificationChannel.WEBSOCKET.value)
        except Exception as e:
            logger.error(f"WebSocket推送失败: notification_id={notification.id}, error={str(e)}")
            if notification.failed_channels is None:
                notification.failed_channels = []
            if NotificationChannel.WEBSOCKET.value not in notification.failed_channels:
                notification.failed_channels.append(NotificationChannel.WEBSOCKET.value)

    async def get_user_notifications(
        self,
        user_id: int,
        skip: int = 0,
        limit: int = 50,
        is_read: Optional[bool] = None,
        notification_type: Optional[NotificationType] = None,
        priority: Optional[NotificationPriority] = None
    ) -> Tuple[int, int, List[Notification]]:
        stmt = select(Notification).where(Notification.user_id == user_id)
        conditions = []
        
        if is_read is not None:
            conditions.append(Notification.is_read == is_read)
        if notification_type:
            conditions.append(Notification.notification_type == notification_type.value)
        if priority:
            conditions.append(Notification.priority == priority.value)
        
        if conditions:
            stmt = stmt.where(and_(*conditions))
        
        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0
        
        unread_stmt = select(func.count(Notification.id)).where(
            and_(Notification.user_id == user_id, Notification.is_read == False)
        )
        unread_result = await self.db.execute(unread_stmt)
        unread_count = unread_result.scalar() or 0
        
        stmt = stmt.order_by(Notification.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()
        
        return total, unread_count, items

    async def get_notification_detail(self, notification_id: int, user_id: int) -> Optional[Notification]:
        stmt = select(Notification).where(
            and_(Notification.id == notification_id, Notification.user_id == user_id)
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_as_read(self, notification_id: int, user_id: int) -> Optional[Notification]:
        notification = await self.get_notification_detail(notification_id, user_id)
        if not notification:
            return None
        
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        await self.db.flush()
        await self.db.refresh(notification)
        return notification

    async def mark_batch_as_read(self, notification_ids: List[int], user_id: int) -> int:
        stmt = (
            update(Notification)
            .where(
                and_(
                    Notification.id.in_(notification_ids),
                    Notification.user_id == user_id,
                    Notification.is_read == False
                )
            )
            .values(is_read=True, read_at=datetime.utcnow())
        )
        result = await self.db.execute(stmt)
        await self.db.flush()
        return result.rowcount or 0

    async def mark_all_as_read(self, user_id: int) -> int:
        stmt = (
            update(Notification)
            .where(
                and_(Notification.user_id == user_id, Notification.is_read == False)
            )
            .values(is_read=True, read_at=datetime.utcnow())
        )
        result = await self.db.execute(stmt)
        await self.db.flush()
        return result.rowcount or 0

    async def get_user_push_subscriptions(self, user_id: int) -> List[PushSubscription]:
        stmt = select(PushSubscription).where(
            and_(PushSubscription.user_id == user_id, PushSubscription.is_active == True)
        ).order_by(PushSubscription.created_at.desc())
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def create_push_subscription(self, user_id: int, request: PushSubscriptionCreate) -> PushSubscription:
        existing_stmt = select(PushSubscription).where(
            and_(PushSubscription.user_id == user_id, PushSubscription.endpoint == request.endpoint)
        )
        existing_result = await self.db.execute(existing_stmt)
        existing = existing_result.scalar_one_or_none()
        
        if existing:
            existing.p256dh = request.p256dh
            existing.auth = request.auth
            existing.device_type = request.device_type
            existing.device_name = request.device_name
            existing.user_agent = request.user_agent
            existing.is_active = True
            existing.last_used = datetime.utcnow()
            subscription = existing
        else:
            subscription = PushSubscription(
                user_id=user_id,
                endpoint=request.endpoint,
                p256dh=request.p256dh,
                auth=request.auth,
                device_type=request.device_type,
                device_name=request.device_name,
                user_agent=request.user_agent,
                is_active=True,
                last_used=datetime.utcnow()
            )
            self.db.add(subscription)
        
        await self.db.flush()
        await self.db.refresh(subscription)
        return subscription

    async def update_push_subscription(
        self, subscription_id: int, user_id: int, request: PushSubscriptionUpdate
    ) -> Optional[PushSubscription]:
        subscription = await self.db.get(PushSubscription, subscription_id)
        if not subscription or subscription.user_id != user_id:
            return None
        
        if request.is_active is not None:
            subscription.is_active = request.is_active
        
        await self.db.flush()
        await self.db.refresh(subscription)
        return subscription

    async def delete_push_subscription(self, subscription_id: int, user_id: int) -> bool:
        subscription = await self.db.get(PushSubscription, subscription_id)
        if not subscription or subscription.user_id != user_id:
            return False
        
        await self.db.delete(subscription)
        await self.db.flush()
        return True

    async def create_message_queue(
        self,
        notification: Notification,
        channel: NotificationChannel,
        recipient: str,
        subject: str,
        content: str
    ) -> MessageQueue:
        queue_item = MessageQueue(
            notification_id=notification.id,
            channel=channel.value,
            recipient=recipient,
            subject=subject,
            content=content,
            priority=notification.priority,
            status="pending",
            scheduled_at=notification.scheduled_at or datetime.utcnow()
        )
        self.db.add(queue_item)
        await self.db.flush()
        await self.db.refresh(queue_item)
        return queue_item

    async def get_pending_message_queue(self, channel: Optional[NotificationChannel] = None, limit: int = 100) -> List[MessageQueue]:
        stmt = select(MessageQueue).where(
            and_(
                MessageQueue.status == "pending",
                MessageQueue.retry_count < MessageQueue.max_retries,
                MessageQueue.scheduled_at <= datetime.utcnow()
            )
        )
        
        if channel:
            stmt = stmt.where(MessageQueue.channel == channel.value)
        
        stmt = stmt.order_by(
            MessageQueue.priority.desc(),
            MessageQueue.scheduled_at.asc()
        ).limit(limit)
        
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def update_message_queue_status(
        self,
        queue_id: int,
        status: str,
        error_message: Optional[str] = None,
        response_data: Optional[Dict[str, Any]] = None
    ) -> Optional[MessageQueue]:
        queue_item = await self.db.get(MessageQueue, queue_id)
        if not queue_item:
            return None
        
        queue_item.status = status
        if status == "sent":
            queue_item.sent_at = datetime.utcnow()
        elif status == "failed":
            queue_item.retry_count += 1
        
        if error_message:
            queue_item.error_message = error_message
        if response_data:
            queue_item.response_data = response_data
        
        await self.db.flush()
        await self.db.refresh(queue_item)
        return queue_item

    async def check_overdue_cases(self) -> List[Notification]:
        now = datetime.utcnow()
        warning_days = 7
        warning_date = now + timedelta(days=warning_days)
        
        stmt = select(Case).where(
            and_(
                Case.status.notin_([CaseStatus.CLOSED, CaseStatus.REJECTED, CaseStatus.WITHDRAWN]),
                Case.deadline <= warning_date
            )
        )
        result = await self.db.execute(stmt)
        cases = result.scalars().all()
        
        notifications = []
        for case in cases:
            if not case.deadline:
                continue
            
            days_left = (case.deadline - now).days
            judge_name = ""
            if case.judge_id:
                judge_stmt = select(Judge).where(Judge.id == case.judge_id)
                judge_result = await self.db.execute(judge_stmt)
                judge = judge_result.scalar_one_or_none()
                if judge:
                    user_stmt = select(User).where(User.id == judge.user_id)
                    user_result = await self.db.execute(user_stmt)
                    user = user_result.scalar_one_or_none()
                    judge_name = user.full_name if user else ""
            
            data = OverdueReminderNotification(
                case_id=case.id,
                case_number=case.case_number,
                case_title=case.title,
                deadline=case.deadline,
                days_overdue=max(0, -days_left),
                responsible_person=judge_name,
                reminder_level="critical" if days_left < 0 else "warning" if days_left <= 3 else "info"
            )
            
            case_notifications = await self.notify_overdue_reminder(data)
            notifications.extend(case_notifications)
        
        return notifications

    async def check_upcoming_hearings(self, hours_before: int = 24) -> List[Notification]:
        now = datetime.utcnow()
        start_time = now + timedelta(hours=hours_before)
        end_time = start_time + timedelta(hours=1)
        
        stmt = select(Hearing).where(
            and_(
                Hearing.start_time >= start_time,
                Hearing.start_time <= end_time,
                Hearing.status == "scheduled"
            )
        )
        result = await self.db.execute(stmt)
        hearings = result.scalars().all()
        
        notifications = []
        for hearing in hearings:
            hearing_notifications = await self.notify_hearing_reminder(hearing, hours_before)
            notifications.extend(hearing_notifications)
        
        return notifications
