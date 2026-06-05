from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict

from app.models.notification import NotificationType, NotificationChannel, NotificationPriority


class NotificationBase(BaseModel):
    user_id: int = Field(..., description="接收用户ID")
    notification_type: NotificationType = Field(..., description="通知类型")
    priority: NotificationPriority = Field(default=NotificationPriority.NORMAL, description="优先级")
    title: str = Field(..., max_length=255, description="通知标题")
    message: str = Field(..., description="通知内容")
    case_id: Optional[int] = Field(None, description="关联案件ID")
    hearing_id: Optional[int] = Field(None, description="关联庭审ID")
    execution_task_id: Optional[int] = Field(None, description="关联执行任务ID")
    evidence_id: Optional[int] = Field(None, description="关联证据ID")
    data: Optional[Dict[str, Any]] = Field(None, description="附加数据")
    action_url: Optional[str] = Field(None, max_length=500, description="操作链接")
    action_text: Optional[str] = Field(None, max_length=100, description="操作文本")
    channels: Optional[List[NotificationChannel]] = Field(None, description="推送渠道")
    scheduled_at: Optional[datetime] = Field(None, description="定时发送时间")
    sender_id: Optional[int] = Field(None, description="发送人ID")
    sender_name: Optional[str] = Field(None, max_length=100, description="发送人姓名")


class NotificationCreate(NotificationBase):
    pass


class NotificationSendRequest(BaseModel):
    template_code: Optional[str] = Field(None, description="模板编码")
    user_ids: List[int] = Field(..., description="接收用户ID列表")
    notification_type: NotificationType = Field(..., description="通知类型")
    priority: NotificationPriority = Field(default=NotificationPriority.NORMAL, description="优先级")
    title: Optional[str] = Field(None, max_length=255, description="通知标题（不使用模板时必填）")
    message: Optional[str] = Field(None, description="通知内容（不使用模板时必填）")
    case_id: Optional[int] = Field(None, description="关联案件ID")
    hearing_id: Optional[int] = Field(None, description="关联庭审ID")
    execution_task_id: Optional[int] = Field(None, description="关联执行任务ID")
    evidence_id: Optional[int] = Field(None, description="关联证据ID")
    variables: Optional[Dict[str, Any]] = Field(None, description="模板变量")
    action_url: Optional[str] = Field(None, max_length=500, description="操作链接")
    action_text: Optional[str] = Field(None, max_length=100, description="操作文本")
    channels: Optional[List[NotificationChannel]] = Field(None, description="推送渠道")
    scheduled_at: Optional[datetime] = Field(None, description="定时发送时间")
    sender_id: Optional[int] = Field(None, description="发送人ID")


class NotificationBatchSendRequest(BaseModel):
    requests: List[NotificationSendRequest] = Field(..., description="批量发送请求列表")


class NotificationMarkReadRequest(BaseModel):
    notification_ids: List[int] = Field(..., description="通知ID列表")


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    notification_type: NotificationType
    priority: NotificationPriority
    title: str
    message: str
    case_id: Optional[int] = None
    hearing_id: Optional[int] = None
    execution_task_id: Optional[int] = None
    evidence_id: Optional[int] = None
    data: Optional[Dict[str, Any]] = None
    action_url: Optional[str] = None
    action_text: Optional[str] = None
    is_read: bool
    read_at: Optional[datetime] = None
    channels: Optional[List[NotificationChannel]] = None
    sent_channels: Optional[List[NotificationChannel]] = None
    failed_channels: Optional[List[NotificationChannel]] = None
    scheduled_at: Optional[datetime] = None
    sent_at: Optional[datetime] = None
    sender_id: Optional[int] = None
    sender_name: Optional[str] = None
    created_at: datetime


class NotificationListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    unread_count: int
    items: List[NotificationResponse]


class PushSubscriptionBase(BaseModel):
    endpoint: str = Field(..., max_length=500, description="推送端点")
    p256dh: Optional[str] = Field(None, max_length=200, description="p256dh密钥")
    auth: Optional[str] = Field(None, max_length=100, description="auth密钥")
    device_type: Optional[str] = Field(None, max_length=50, description="设备类型")
    device_name: Optional[str] = Field(None, max_length=100, description="设备名称")
    user_agent: Optional[str] = Field(None, max_length=500, description="用户代理")


class PushSubscriptionCreate(PushSubscriptionBase):
    pass


class PushSubscriptionUpdate(BaseModel):
    is_active: Optional[bool] = Field(None, description="是否启用")


class PushSubscriptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    endpoint: str
    p256dh: Optional[str] = None
    auth: Optional[str] = None
    device_type: Optional[str] = None
    device_name: Optional[str] = None
    user_agent: Optional[str] = None
    is_active: bool
    last_used: Optional[datetime] = None
    created_at: datetime


class NotificationTemplateBase(BaseModel):
    template_code: str = Field(..., max_length=50, description="模板编码")
    notification_type: NotificationType = Field(..., description="通知类型")
    channel: NotificationChannel = Field(..., description="推送渠道")
    language: str = Field(default="zh-CN", max_length=10, description="语言")
    title_template: str = Field(..., max_length=500, description="标题模板")
    content_template: str = Field(..., description="内容模板")
    variables: Optional[List[str]] = Field(None, description="可用变量列表")
    priority: NotificationPriority = Field(default=NotificationPriority.NORMAL, description="默认优先级")
    enabled_channels: Optional[List[NotificationChannel]] = Field(None, description="启用的推送渠道")
    is_active: bool = Field(default=True, description="是否启用")


class NotificationTemplateCreate(NotificationTemplateBase):
    pass


class NotificationTemplateUpdate(BaseModel):
    title_template: Optional[str] = Field(None, max_length=500, description="标题模板")
    content_template: Optional[str] = Field(None, description="内容模板")
    variables: Optional[List[str]] = Field(None, description="可用变量列表")
    priority: Optional[NotificationPriority] = Field(None, description="默认优先级")
    enabled_channels: Optional[List[NotificationChannel]] = Field(None, description="启用的推送渠道")
    is_active: Optional[bool] = Field(None, description="是否启用")


class NotificationTemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    template_code: str
    notification_type: NotificationType
    channel: NotificationChannel
    language: str
    title_template: str
    content_template: str
    variables: Optional[List[str]] = None
    priority: NotificationPriority
    enabled_channels: Optional[List[NotificationChannel]] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CaseStatusChangeNotification(BaseModel):
    case_id: int = Field(..., description="案件ID")
    case_number: str = Field(..., description="案件编号")
    case_title: str = Field(..., description="案件标题")
    old_status: str = Field(..., description="原状态")
    new_status: str = Field(..., description="新状态")
    changed_by: Optional[str] = Field(None, description="变更人")
    changed_at: datetime = Field(..., description="变更时间")
    remarks: Optional[str] = Field(None, description="备注")


class CaseAssignedNotification(BaseModel):
    case_id: int = Field(..., description="案件ID")
    case_number: str = Field(..., description="案件编号")
    case_title: str = Field(..., description="案件标题")
    judge_id: int = Field(..., description="法官ID")
    judge_name: str = Field(..., description="法官姓名")
    department: Optional[str] = Field(None, description="所属部门")
    assigned_at: datetime = Field(..., description="分配时间")


class EvidenceReviewNotification(BaseModel):
    evidence_id: int = Field(..., description="证据ID")
    case_id: int = Field(..., description="案件ID")
    case_number: str = Field(..., description="案件编号")
    evidence_name: str = Field(..., description="证据名称")
    review_result: str = Field(..., description="审核结果")
    reviewed_by: Optional[str] = Field(None, description="审核人")
    reviewed_at: datetime = Field(..., description="审核时间")
    rejection_reason: Optional[str] = Field(None, description="驳回理由")


class HearingScheduledNotification(BaseModel):
    hearing_id: int = Field(..., description="庭审ID")
    case_id: int = Field(..., description="案件ID")
    case_number: str = Field(..., description="案件编号")
    case_title: str = Field(..., description="案件标题")
    hearing_type: str = Field(..., description="庭审类型")
    courtroom: Optional[str] = Field(None, description="法庭")
    start_time: datetime = Field(..., description="开始时间")
    end_time: Optional[datetime] = Field(None, description="结束时间")
    judge_name: Optional[str] = Field(None, description="主审法官")
    participants: Optional[List[str]] = Field(None, description="参与人员")


class OverdueReminderNotification(BaseModel):
    case_id: int = Field(..., description="案件ID")
    case_number: str = Field(..., description="案件编号")
    case_title: str = Field(..., description="案件标题")
    deadline: datetime = Field(..., description="截止日期")
    days_overdue: int = Field(..., description="超期天数")
    responsible_person: str = Field(..., description="责任人")
    reminder_level: str = Field(default="warning", description="提醒级别")


class RiskAlertNotification(BaseModel):
    alert_id: int = Field(..., description="预警ID")
    case_id: Optional[int] = Field(None, description="案件ID")
    case_number: Optional[str] = Field(None, description="案件编号")
    alert_type: str = Field(..., description="预警类型")
    alert_level: str = Field(..., description="预警级别")
    title: str = Field(..., description="预警标题")
    message: str = Field(..., description="预警内容")
    suggestions: Optional[List[str]] = Field(None, description="处理建议")
    created_at: datetime = Field(..., description="创建时间")


class MessageQueueStatus(BaseModel):
    id: int
    notification_id: Optional[int] = None
    channel: NotificationChannel
    recipient: str
    status: str
    retry_count: int
    max_retries: int
    scheduled_at: Optional[datetime] = None
    sent_at: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
