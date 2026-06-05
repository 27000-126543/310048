from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.database import get_db
from app.models.hearing import Courtroom, CourtroomBooking, CourtroomStatus, Hearing, HearingStatus
from app.schemas.hearing import (
    CourtroomCreate, CourtroomUpdate, CourtroomResponse,
    CourtroomListResponse, CourtroomAvailabilityRequest,
    CourtroomAvailabilityResponse, CourtroomBookingRequest,
    CourtroomBookingResponse, CourtroomLockRequest
)
from app.services.hearing_service import HearingService

router = APIRouter(prefix="/courtrooms", tags=["courtrooms"])


@router.post("", response_model=CourtroomResponse, status_code=status.HTTP_201_CREATED)
async def create_courtroom(
    request: CourtroomCreate,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Courtroom).where(
        or_(
            Courtroom.code == request.code,
            Courtroom.name == request.name
        )
    )
    result = await db.execute(stmt)
    existing = result.scalar_one_or_none()

    if existing:
        if existing.code == request.code:
            raise HTTPException(status_code=400, detail="法庭编号已存在")
        else:
            raise HTTPException(status_code=400, detail="法庭名称已存在")

    courtroom = Courtroom(**request.model_dump())
    db.add(courtroom)
    await db.commit()
    await db.refresh(courtroom)

    return CourtroomResponse.model_validate(courtroom)


@router.get("", response_model=CourtroomListResponse)
async def get_courtrooms(
    building: Optional[str] = None,
    status: Optional[CourtroomStatus] = None,
    is_active: Optional[bool] = True,
    min_capacity: Optional[int] = None,
    has_recording: Optional[bool] = None,
    has_live_broadcast: Optional[bool] = None,
    has_video_conference: Optional[bool] = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Courtroom)

    conditions = []
    if building:
        conditions.append(Courtroom.building == building)
    if status:
        conditions.append(Courtroom.status == status)
    if is_active is not None:
        conditions.append(Courtroom.is_active == is_active)
    if min_capacity:
        conditions.append(Courtroom.capacity >= min_capacity)
    if has_recording is not None:
        conditions.append(Courtroom.has_recording == has_recording)
    if has_live_broadcast is not None:
        conditions.append(Courtroom.has_live_broadcast == has_live_broadcast)
    if has_video_conference is not None:
        conditions.append(Courtroom.has_video_conference == has_video_conference)

    if conditions:
        stmt = stmt.where(and_(*conditions))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await db.execute(count_stmt)
    total = total_result.scalar()

    stmt = stmt.order_by(Courtroom.building, Courtroom.floor, Courtroom.code).offset(skip).limit(limit)
    result = await db.execute(stmt)
    courtrooms = result.scalars().all()

    return CourtroomListResponse(
        total=total,
        items=[CourtroomResponse.model_validate(c) for c in courtrooms]
    )


@router.get("/{courtroom_id}", response_model=CourtroomResponse)
async def get_courtroom(
    courtroom_id: int,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Courtroom).where(Courtroom.id == courtroom_id)
    result = await db.execute(stmt)
    courtroom = result.scalar_one_or_none()

    if not courtroom:
        raise HTTPException(status_code=404, detail="法庭不存在")

    return CourtroomResponse.model_validate(courtroom)


@router.put("/{courtroom_id}", response_model=CourtroomResponse)
async def update_courtroom(
    courtroom_id: int,
    request: CourtroomUpdate,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Courtroom).where(Courtroom.id == courtroom_id)
    result = await db.execute(stmt)
    courtroom = result.scalar_one_or_none()

    if not courtroom:
        raise HTTPException(status_code=404, detail="法庭不存在")

    if request.code and request.code != courtroom.code:
        code_check = select(Courtroom).where(
            and_(
                Courtroom.code == request.code,
                Courtroom.id != courtroom_id
            )
        )
        code_result = await db.execute(code_check)
        if code_result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="法庭编号已存在")

    if request.name and request.name != courtroom.name:
        name_check = select(Courtroom).where(
            and_(
                Courtroom.name == request.name,
                Courtroom.id != courtroom_id
            )
        )
        name_result = await db.execute(name_check)
        if name_result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="法庭名称已存在")

    update_data = request.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(courtroom, field, value)

    courtroom.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(courtroom)

    return CourtroomResponse.model_validate(courtroom)


@router.delete("/{courtroom_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_courtroom(
    courtroom_id: int,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Courtroom).where(Courtroom.id == courtroom_id)
    result = await db.execute(stmt)
    courtroom = result.scalar_one_or_none()

    if not courtroom:
        raise HTTPException(status_code=404, detail="法庭不存在")

    courtroom.is_active = False
    courtroom.status = CourtroomStatus.MAINTENANCE
    courtroom.updated_at = datetime.utcnow()

    await db.commit()


@router.post("/check-availability", response_model=List[CourtroomAvailabilityResponse])
async def check_availability(
    request: CourtroomAvailabilityRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)
    availability = await service.get_available_courtrooms(request)
    return availability


@router.get("/{courtroom_id}/availability")
async def get_courtroom_availability(
    courtroom_id: int,
    start_time: datetime,
    end_time: datetime,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)
    is_available, conflicts = await service.check_courtroom_availability(
        courtroom_id, start_time, end_time
    )

    return {
        "courtroom_id": courtroom_id,
        "is_available": is_available,
        "start_time": start_time,
        "end_time": end_time,
        "conflicts": conflicts
    }


@router.get("/{courtroom_id}/schedule")
async def get_courtroom_schedule(
    courtroom_id: int,
    start_date: datetime,
    end_date: datetime,
    db: AsyncSession = Depends(get_db)
):
    courtroom_stmt = select(Courtroom).where(Courtroom.id == courtroom_id)
    courtroom_result = await db.execute(courtroom_stmt)
    courtroom = courtroom_result.scalar_one_or_none()

    if not courtroom:
        raise HTTPException(status_code=404, detail="法庭不存在")

    schedule = []

    hearing_stmt = select(Hearing).where(
        and_(
            Hearing.courtroom_id == courtroom_id,
            Hearing.status.in_([HearingStatus.SCHEDULED, HearingStatus.CONFIRMED, HearingStatus.IN_PROGRESS]),
            Hearing.start_time >= start_date,
            Hearing.start_time <= end_date
        )
    ).order_by(Hearing.start_time)

    hearing_result = await db.execute(hearing_stmt)
    for hearing in hearing_result.scalars().all():
        schedule.append({
            "type": "hearing",
            "id": hearing.id,
            "title": f"庭审 #{hearing.hearing_number}",
            "start_time": hearing.start_time,
            "end_time": hearing.end_time,
            "status": hearing.status,
            "case_id": hearing.case_id,
            "hearing_type": hearing.hearing_type
        })

    booking_stmt = select(CourtroomBooking).where(
        and_(
            CourtroomBooking.courtroom_id == courtroom_id,
            CourtroomBooking.status == "confirmed",
            CourtroomBooking.start_time >= start_date,
            CourtroomBooking.start_time <= end_date
        )
    ).order_by(CourtroomBooking.start_time)

    booking_result = await db.execute(booking_stmt)
    for booking in booking_result.scalars().all():
        schedule.append({
            "type": "booking",
            "id": booking.id,
            "title": booking.title,
            "start_time": booking.start_time,
            "end_time": booking.end_time,
            "status": booking.status,
            "booking_type": booking.booking_type
        })

    schedule.sort(key=lambda x: x["start_time"])

    return {
        "courtroom_id": courtroom_id,
        "courtroom_name": courtroom.name,
        "start_date": start_date,
        "end_date": end_date,
        "total_events": len(schedule),
        "schedule": schedule
    }


@router.post("/bookings", response_model=CourtroomBookingResponse, status_code=status.HTTP_201_CREATED)
async def book_courtroom(
    request: CourtroomBookingRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    try:
        booking = await service.book_courtroom(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return CourtroomBookingResponse.model_validate(booking)


@router.get("/{courtroom_id}/bookings")
async def get_courtroom_bookings(
    courtroom_id: int,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(CourtroomBooking).where(CourtroomBooking.courtroom_id == courtroom_id)

    if start_date:
        stmt = stmt.where(CourtroomBooking.start_time >= start_date)
    if end_date:
        stmt = stmt.where(CourtroomBooking.start_time <= end_date)
    if status:
        stmt = stmt.where(CourtroomBooking.status == status)

    stmt = stmt.order_by(CourtroomBooking.start_time.desc())

    result = await db.execute(stmt)
    bookings = result.scalars().all()

    return {
        "courtroom_id": courtroom_id,
        "total": len(bookings),
        "items": [CourtroomBookingResponse.model_validate(b) for b in bookings]
    }


@router.delete("/bookings/{booking_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_booking(
    booking_id: int,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    try:
        await service.cancel_booking(booking_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/lock", status_code=status.HTTP_200_OK)
async def lock_courtroom(
    request: CourtroomLockRequest,
    db: AsyncSession = Depends(get_db)
):
    service = HearingService(db)

    result = await service.lock_courtroom(
        courtroom_id=request.courtroom_id,
        start_time=request.start_time,
        end_time=request.end_time,
        reason=request.reason,
        locked_by=request.locked_by,
        lock_duration_minutes=request.lock_duration_minutes
    )

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])

    return result


@router.post("/{courtroom_id}/unlock", status_code=status.HTTP_200_OK)
async def unlock_courtroom(
    courtroom_id: int,
    booking_id: int,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(CourtroomBooking).where(
        and_(
            CourtroomBooking.id == booking_id,
            CourtroomBooking.courtroom_id == courtroom_id,
            CourtroomBooking.booking_type == "temporary_lock"
        )
    )
    result = await db.execute(stmt)
    booking = result.scalar_one_or_none()

    if not booking:
        raise HTTPException(status_code=404, detail="锁定记录不存在")

    booking.status = "cancelled"
    await db.commit()

    return {
        "success": True,
        "message": "法庭已解锁"
    }


@router.get("/{courtroom_id}/statistics")
async def get_courtroom_statistics(
    courtroom_id: int,
    start_date: datetime,
    end_date: datetime,
    db: AsyncSession = Depends(get_db)
):
    courtroom_stmt = select(Courtroom).where(Courtroom.id == courtroom_id)
    courtroom_result = await db.execute(courtroom_stmt)
    courtroom = courtroom_result.scalar_one_or_none()

    if not courtroom:
        raise HTTPException(status_code=404, detail="法庭不存在")

    hearing_count_stmt = select(func.count(Hearing.id)).where(
        and_(
            Hearing.courtroom_id == courtroom_id,
            Hearing.start_time >= start_date,
            Hearing.start_time <= end_date,
            Hearing.status != HearingStatus.CANCELLED
        )
    )
    hearing_count_result = await db.execute(hearing_count_stmt)
    total_hearings = hearing_count_result.scalar()

    status_counts_stmt = select(
        Hearing.status, func.count(Hearing.id)
    ).where(
        and_(
            Hearing.courtroom_id == courtroom_id,
            Hearing.start_time >= start_date,
            Hearing.start_time <= end_date
        )
    ).group_by(Hearing.status)

    status_counts_result = await db.execute(status_counts_stmt)
    status_counts = {row[0]: row[1] for row in status_counts_result.all()}

    booking_count_stmt = select(func.count(CourtroomBooking.id)).where(
        and_(
            CourtroomBooking.courtroom_id == courtroom_id,
            CourtroomBooking.start_time >= start_date,
            CourtroomBooking.start_time <= end_date,
            CourtroomBooking.status == "confirmed"
        )
    )
    booking_count_result = await db.execute(booking_count_stmt)
    total_bookings = booking_count_result.scalar()

    total_days = (end_date.date() - start_date.date()).days + 1
    utilization_hours = 0.0

    utilization_stmt = select(Hearing.start_time, Hearing.end_time).where(
        and_(
            Hearing.courtroom_id == courtroom_id,
            Hearing.start_time >= start_date,
            Hearing.start_time <= end_date,
            Hearing.status.in_([HearingStatus.COMPLETED, HearingStatus.IN_PROGRESS, HearingStatus.CONFIRMED])
        )
    )
    utilization_result = await db.execute(utilization_stmt)
    for start, end in utilization_result.all():
        utilization_hours += (end - start).total_seconds() / 3600

    total_available_hours = total_days * 8
    utilization_rate = (utilization_hours / total_available_hours * 100) if total_available_hours > 0 else 0

    return {
        "courtroom_id": courtroom_id,
        "courtroom_name": courtroom.name,
        "period": {
            "start_date": start_date,
            "end_date": end_date,
            "total_days": total_days
        },
        "total_hearings": total_hearings,
        "total_bookings": total_bookings,
        "status_breakdown": status_counts,
        "utilization": {
            "used_hours": round(utilization_hours, 2),
            "available_hours": total_available_hours,
            "utilization_rate": round(utilization_rate, 2)
        }
    }


@router.get("/buildings/list")
async def get_buildings(
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Courtroom.building).distinct().where(
        and_(
            Courtroom.building.isnot(None),
            Courtroom.is_active == True
        )
    )
    result = await db.execute(stmt)
    buildings = [row[0] for row in result.all()]

    return {
        "buildings": buildings
    }
