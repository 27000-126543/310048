from datetime import datetime, timedelta
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.database import get_db
from app.models.hearing import Hearing, HearingNegotiation, HearingStatus
from app.models.case import Case
from app.models.user import User
from app.schemas.hearing import (
    HearingScheduleRequest, HearingCreate, HearingUpdate,
    HearingResponse, HearingListResponse, ConflictDetectionResult,
    RecommendedTimeSlot, TimeRecommendationRequest,
    HearingConfirmRequest, HearingNegotiationRequest,
    HearingNegotiationResponseRequest, HearingNegotiationResponse,
    ParticipantInfo, ParticipantType, ConflictDetail
)
from app.services.hearing_service import HearingService
from app.tasks.hearing_tasks import (
    send_hearing_notification, send_negotiation_reminder
)

router = APIRouter(prefix="/hearings", tags=["hearings"])


@router.post("/schedule", response_model=dict, status_code=status.HTTP_201_CREATED)
async def schedule_hearing(
    request: HearingScheduleRequest,
    created_by: int = Query(..., description="创建人ID"),
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    try:
        result = await service.schedule_hearing(request, created_by)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not result["success"]:
        return {
            "success": False,
            "message": result["message"],
            "has_conflicts": result["has_conflicts"],
            "conflict_result": result["conflict_result"],
            "courtroom_available": result["courtroom_available"],
            "recommendations": result["recommendations"]
        }

    hearing = result["hearing"]

    if result["has_conflicts"]:
        recommend_request = TimeRecommendationRequest(
            case_id=request.case_id,
            hearing_type=request.hearing_type,
            date_range_start=request.start_time.date(),
            date_range_end=request.start_time.date() + timedelta(days=14),
            duration_minutes=request.duration_minutes or 60,
            judge_id=request.judge_id,
            prosecutors=request.prosecutors,
            defense_attorneys=request.defense_attorneys,
            parties=request.parties,
            preferred_courtroom_ids=[request.courtroom_id] if request.courtroom_id else []
        )
        recommendations = await service.recommend_times(recommend_request)

        await service.send_negotiation_reminder(
            hearing_id=hearing.id,
            conflict_details=result["conflict_result"].conflicts,
            proposed_times=[
                {
                    'start_time': r.start_time,
                    'end_time': r.end_time
                }
                for r in recommendations[:3]
            ]
        )

        return {
            "success": True,
            "message": "排期成功但存在冲突，已发送协商提醒",
            "hearing": HearingResponse.model_validate(hearing),
            "has_conflicts": True,
            "conflict_result": result["conflict_result"],
            "recommendations": recommendations
        }

    try:
        send_hearing_notification.delay(hearing.id, "scheduled")
    except Exception:
        pass

    return {
        "success": True,
        "message": result["message"],
        "hearing": HearingResponse.model_validate(hearing),
        "has_conflicts": False
    }


@router.post("/detect-conflicts", response_model=ConflictDetectionResult)
async def detect_conflicts(
    start_time: datetime,
    end_time: datetime,
    judge_id: Optional[int] = None,
    exclude_hearing_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)
    result = await service.detect_conflicts(
        start_time=start_time,
        end_time=end_time,
        judge_id=judge_id,
        exclude_hearing_id=exclude_hearing_id
    )
    return result


@router.post("/recommend-times", response_model=List[RecommendedTimeSlot])
async def recommend_times(
    request: TimeRecommendationRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)
    try:
        recommendations = await service.recommend_times(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return recommendations


@router.get("", response_model=HearingListResponse)
async def get_hearings(
    case_id: Optional[int] = None,
    judge_id: Optional[int] = None,
    status: Optional[HearingStatus] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    has_conflicts: Optional[bool] = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Hearing)

    conditions = []
    if case_id:
        conditions.append(Hearing.case_id == case_id)
    if judge_id:
        conditions.append(Hearing.judge_id == judge_id)
    if status:
        conditions.append(Hearing.status == status)
    if start_date:
        conditions.append(Hearing.start_time >= start_date)
    if end_date:
        conditions.append(Hearing.start_time <= end_date)
    if has_conflicts is not None:
        conditions.append(Hearing.has_conflicts == has_conflicts)

    if conditions:
        stmt = stmt.where(and_(*conditions))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await db.execute(count_stmt)
    total = total_result.scalar()

    stmt = stmt.order_by(Hearing.start_time.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    hearings = result.scalars().all()

    return HearingListResponse(
        total=total,
        items=[HearingResponse.model_validate(h) for h in hearings]
    )


@router.get("/{hearing_id}", response_model=HearingResponse)
async def get_hearing(
    hearing_id: int,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Hearing).where(Hearing.id == hearing_id)
    result = await db.execute(stmt)
    hearing = result.scalar_one_or_none()

    if not hearing:
        raise HTTPException(status_code=404, detail="庭审不存在")

    return HearingResponse.model_validate(hearing)


@router.post("/{hearing_id}/confirm", response_model=HearingResponse)
async def confirm_hearing(
    hearing_id: int,
    request: HearingConfirmRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    try:
        hearing = await service.confirm_hearing(
            hearing_id=hearing_id,
            confirmed_by=request.confirmed_by,
            lock_courtroom=request.lock_courtroom
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if request.send_notifications:
        send_hearing_notification.delay(hearing_id, "confirmed")

    return HearingResponse.model_validate(hearing)


@router.put("/{hearing_id}", response_model=HearingResponse)
async def update_hearing(
    hearing_id: int,
    request: HearingUpdate,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Hearing).where(Hearing.id == hearing_id)
    result = await db.execute(stmt)
    hearing = result.scalar_one_or_none()

    if not hearing:
        raise HTTPException(status_code=404, detail="庭审不存在")

    old_start_time = hearing.start_time
    old_end_time = hearing.end_time

    update_data = request.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(hearing, field, value)

    hearing.updated_at = datetime.utcnow()

    if request.start_time and request.start_time != old_start_time:
        send_hearing_notification.delay(
            hearing_id, "rescheduled",
            {"change_reason": "排期时间已调整"}
        )

    await db.commit()
    await db.refresh(hearing)

    return HearingResponse.model_validate(hearing)


@router.delete("/{hearing_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_hearing(
    hearing_id: int,
    cancel_reason: str = "案件已撤诉或调解",
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Hearing).where(Hearing.id == hearing_id)
    result = await db.execute(stmt)
    hearing = result.scalar_one_or_none()

    if not hearing:
        raise HTTPException(status_code=404, detail="庭审不存在")

    hearing.status = HearingStatus.CANCELLED
    hearing.updated_at = datetime.utcnow()

    send_hearing_notification.delay(
        hearing_id, "cancelled",
        {"cancel_reason": cancel_reason}
    )

    await db.commit()


@router.post("/negotiations", response_model=HearingNegotiationResponse, status_code=status.HTTP_201_CREATED)
async def create_negotiation(
    request: HearingNegotiationRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    try:
        negotiation = await service.create_negotiation(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    send_negotiation_reminder.delay(negotiation.id)

    return HearingNegotiationResponse.model_validate(negotiation)


@router.post("/negotiations/{negotiation_id}/respond", response_model=HearingNegotiationResponse)
async def respond_to_negotiation(
    negotiation_id: int,
    request: HearingNegotiationResponseRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    try:
        negotiation = await service.respond_to_negotiation(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return HearingNegotiationResponse.model_validate(negotiation)


@router.get("/{hearing_id}/negotiations", response_model=List[HearingNegotiationResponse])
async def get_hearing_negotiations(
    hearing_id: int,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(HearingNegotiation).where(
        HearingNegotiation.hearing_id == hearing_id
    ).order_by(HearingNegotiation.created_at.desc())

    result = await db.execute(stmt)
    negotiations = result.scalars().all()

    return [HearingNegotiationResponse.model_validate(n) for n in negotiations]


@router.post("/{hearing_id}/send-reminder")
async def send_hearing_reminder(
    hearing_id: int,
    reminder_type: str = "reminder_24h",
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Hearing).where(Hearing.id == hearing_id)
    result = await db.execute(stmt)
    hearing = result.scalar_one_or_none()

    if not hearing:
        raise HTTPException(status_code=404, detail="庭审不存在")

    valid_types = ["reminder_24h", "reminder_1h", "scheduled", "confirmed"]
    if reminder_type not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=f"无效的提醒类型，必须是: {', '.join(valid_types)}"
        )

    task_result = send_hearing_notification.delay(hearing_id, reminder_type)

    return {
        "success": True,
        "message": f"已发送{reminder_type}提醒",
        "task_id": task_result.id
    }


@router.get("/calendar/judge/{judge_id}")
async def get_judge_calendar(
    judge_id: int,
    start_date: datetime,
    end_date: datetime,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Hearing).where(
        and_(
            Hearing.judge_id == judge_id,
            Hearing.status.in_([HearingStatus.SCHEDULED, HearingStatus.CONFIRMED, HearingStatus.IN_PROGRESS]),
            Hearing.start_time >= start_date,
            Hearing.start_time <= end_date
        )
    ).order_by(Hearing.start_time)

    result = await db.execute(stmt)
    hearings = result.scalars().all()

    calendar_events = []
    for hearing in hearings:
        case_stmt = select(Case).where(Case.id == hearing.case_id)
        case_result = await db.execute(case_stmt)
        case = case_result.scalar_one_or_none()

        calendar_events.append({
            "id": hearing.id,
            "title": f"{hearing.hearing_type} - {case.case_number if case else '未知案件'}",
            "start": hearing.start_time,
            "end": hearing.end_time,
            "status": hearing.status,
            "courtroom": hearing.courtroom.name if hearing.courtroom else None,
            "case_number": case.case_number if case else None,
            "has_conflicts": hearing.has_conflicts
        })

    return {
        "judge_id": judge_id,
        "start_date": start_date,
        "end_date": end_date,
        "events": calendar_events
    }


@router.get("/today")
async def get_today_hearings(
    db: AsyncSession = Depends(get_db)
):
    today = datetime.utcnow().date()
    tomorrow = today + timedelta(days=1)

    stmt = select(Hearing).where(
        and_(
            Hearing.status.in_([HearingStatus.SCHEDULED, HearingStatus.CONFIRMED, HearingStatus.IN_PROGRESS]),
            func.date(Hearing.start_time) == today
        )
    ).order_by(Hearing.start_time)

    result = await db.execute(stmt)
    hearings = result.scalars().all()

    return {
        "date": today.isoformat(),
        "total": len(hearings),
        "items": [HearingResponse.model_validate(h) for h in hearings]
    }
