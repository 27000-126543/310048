from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.evidence import EvidenceStatus, EvidenceType
from app.schemas.evidence import (
    EvidenceSubmit,
    EvidenceCorrectionSubmit,
    EvidenceReview,
    EvidenceResponse,
    EvidenceListResponse,
    EvidenceValidationResult,
    EvidenceDeadlineReminder,
    EvidenceWithdrawnResult,
)
from app.services.evidence_service import EvidenceService
from app.tasks.evidence_tasks import (
    validate_evidence_async,
    withdraw_overdue_evidence,
    send_deadline_reminders,
)

router = APIRouter(prefix="/evidences", tags=["evidences"])


@router.post("", response_model=EvidenceResponse, status_code=status.HTTP_201_CREATED)
async def submit_evidence(
    submit_data: EvidenceSubmit,
    db: AsyncSession = Depends(get_db),
):
    """提交证据"""
    service = EvidenceService(db)
    evidence = await service.submit_evidence(submit_data)
    return EvidenceResponse.model_validate(evidence)


@router.get("", response_model=EvidenceListResponse)
async def list_evidences(
    case_id: Optional[int] = Query(None, description="案件ID"),
    status: Optional[EvidenceStatus] = Query(None, description="证据状态"),
    evidence_type: Optional[EvidenceType] = Query(None, description="证据类型"),
    submitter_id: Optional[int] = Query(None, description="提交人ID"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    db: AsyncSession = Depends(get_db),
):
    """获取证据列表"""
    service = EvidenceService(db)
    total, items = await service.list_evidences(
        case_id=case_id,
        status=status,
        evidence_type=evidence_type,
        submitter_id=submitter_id,
        page=page,
        page_size=page_size,
    )
    return EvidenceListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=[EvidenceResponse.model_validate(item) for item in items],
    )


@router.get("/{evidence_id}", response_model=EvidenceResponse)
async def get_evidence(
    evidence_id: int,
    db: AsyncSession = Depends(get_db),
):
    """获取证据详情"""
    service = EvidenceService(db)
    evidence = await service.get_evidence(evidence_id)
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"证据 {evidence_id} 不存在",
        )
    return EvidenceResponse.model_validate(evidence)


@router.post("/{evidence_id}/validate", response_model=EvidenceValidationResult)
async def validate_evidence(
    evidence_id: int,
    async_validate: bool = Query(False, description="是否异步验证"),
    db: AsyncSession = Depends(get_db),
):
    """验证证据"""
    service = EvidenceService(db)
    evidence = await service.get_evidence(evidence_id)
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"证据 {evidence_id} 不存在",
        )

    if async_validate:
        task = validate_evidence_async.delay(evidence_id)
        raise HTTPException(
            status_code=status.HTTP_202_ACCEPTED,
            detail={
                "message": "异步验证任务已提交",
                "task_id": task.id,
            },
        )

    result = await service.validate_evidence(evidence)
    return result


@router.post("/review", response_model=EvidenceResponse)
async def review_evidence(
    review_data: EvidenceReview,
    db: AsyncSession = Depends(get_db),
):
    """审核证据"""
    service = EvidenceService(db)
    try:
        evidence = await service.review_evidence(review_data)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    return EvidenceResponse.model_validate(evidence)


@router.post("/correction", response_model=EvidenceResponse)
async def submit_correction(
    correction_data: EvidenceCorrectionSubmit,
    db: AsyncSession = Depends(get_db),
):
    """提交证据补正"""
    service = EvidenceService(db)
    try:
        evidence = await service.submit_correction(correction_data)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    return EvidenceResponse.model_validate(evidence)


@router.post("/{evidence_id}/deadline", response_model=EvidenceResponse)
async def set_correction_deadline(
    evidence_id: int,
    deadline: datetime,
    reviewer_id: int,
    db: AsyncSession = Depends(get_db),
):
    """设置补正期限"""
    service = EvidenceService(db)
    try:
        evidence = await service.set_correction_deadline(evidence_id, deadline, reviewer_id)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    return EvidenceResponse.model_validate(evidence)


@router.get("/deadline/reminders", response_model=list[EvidenceDeadlineReminder])
async def get_deadline_reminders(
    hours_before: int = Query(24, ge=1, description="提前多少小时提醒"),
    db: AsyncSession = Depends(get_db),
):
    """获取即将到期的补正提醒"""
    service = EvidenceService(db)
    reminders = await service.get_deadline_reminders(hours_before=hours_before)
    return [EvidenceDeadlineReminder(**r) for r in reminders]


@router.post("/deadline/send-reminders")
async def send_reminders(
    hours_before: int = Query(24, ge=1, description="提前多少小时提醒"),
):
    """发送补正提醒"""
    task = send_deadline_reminders.delay(hours_before)
    return {
        "status": "accepted",
        "task_id": task.id,
        "message": f"提醒发送任务已提交，将为未来 {hours_before} 小时内到期的证据发送提醒",
    }


@router.post("/{evidence_id}/withdraw", response_model=EvidenceWithdrawnResult)
async def withdraw_evidence(
    evidence_id: int,
    db: AsyncSession = Depends(get_db),
):
    """手动触发证据撤回（超期未补正）"""
    service = EvidenceService(db)
    evidence = await service.get_evidence(evidence_id)
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"证据 {evidence_id} 不存在",
        )

    if evidence.status != EvidenceStatus.NEEDS_CORRECTION:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"证据状态为 {evidence.status}，无法撤回",
        )

    now = datetime.utcnow()
    if evidence.correction_deadline and evidence.correction_deadline > now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"补正期限未到（{evidence.correction_deadline}），暂不撤回",
        )

    task = withdraw_overdue_evidence.delay(evidence_id)
    return {
        "status": "accepted",
        "evidence_id": evidence_id,
        "title": evidence.title,
        "case_id": evidence.case_id,
        "reason": "手动触发撤回，补正期限已过",
        "withdrawn_at": now,
        "task_id": task.id,
    }


@router.post("/withdraw-overdue", response_model=list[EvidenceWithdrawnResult])
async def withdraw_overdue_evidences(
    db: AsyncSession = Depends(get_db),
):
    """批量撤回所有超期未补正的证据"""
    service = EvidenceService(db)
    withdrawn = await service.withdraw_overdue_evidences()

    now = datetime.utcnow()
    return [
        EvidenceWithdrawnResult(
            evidence_id=e.id,
            title=e.title,
            case_id=e.case_id,
            reason=e.extra_data.get('withdraw_reason', '补正期限已过，自动撤回') if e.extra_data else '补正期限已过，自动撤回',
            withdrawn_at=now,
        )
        for e in withdrawn
    ]
