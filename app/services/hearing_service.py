from datetime import datetime, timedelta, date, time
from typing import Optional, List, Dict, Any, Tuple, Set
from collections import defaultdict
import uuid

from sqlalchemy import and_, or_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.models.hearing import (
    Hearing, Courtroom, CourtroomBooking, HearingNegotiation,
    HearingStatus, CourtroomStatus
)
from app.models.case import Case, CalendarEvent, CasePriority, CaseComplexity
from app.models.user import Judge, User
from app.schemas.hearing import (
    HearingScheduleRequest, ConflictDetectionResult, ConflictDetail,
    ParticipantType, ParticipantInfo, RecommendedTimeSlot,
    TimeRecommendationRequest, CourtroomAvailabilityRequest,
    CourtroomAvailabilityResponse, CourtroomBookingRequest,
    HearingNegotiationRequest, HearingNegotiationResponseRequest,
    TimeSlot
)


class HearingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def detect_conflicts(
        self,
        start_time: datetime,
        end_time: datetime,
        judge_id: Optional[int] = None,
        prosecutors: List[ParticipantInfo] = None,
        defense_attorneys: List[ParticipantInfo] = None,
        parties: List[ParticipantInfo] = None,
        exclude_hearing_id: Optional[int] = None
    ) -> ConflictDetectionResult:
        result = ConflictDetectionResult()
        conflicts: List[ConflictDetail] = []
        conflicting_participants: Set[int] = set()
        total_overlap = 0

        all_participants = []

        if judge_id:
            all_participants.append(
                ParticipantInfo(
                    id=judge_id,
                    name="",
                    role="judge",
                    type=ParticipantType.JUDGE
                )
            )

        for p in (prosecutors or []):
            if p.id:
                all_participants.append(
                    ParticipantInfo(
                        id=p.id, name=p.name, role=p.role,
                        type=ParticipantType.PROSECUTOR,
                        phone=p.phone, email=p.email
                    )
                )

        for p in (defense_attorneys or []):
            if p.id:
                all_participants.append(
                    ParticipantInfo(
                        id=p.id, name=p.name, role=p.role,
                        type=ParticipantType.DEFENSE_ATTORNEY,
                        phone=p.phone, email=p.email
                    )
                )

        for p in (parties or []):
            if p.id:
                all_participants.append(
                    ParticipantInfo(
                        id=p.id, name=p.name, role=p.role,
                        type=ParticipantType.PARTY,
                        phone=p.phone, email=p.email
                    )
                )

        for participant in all_participants:
            if not participant.id:
                continue

            participant_conflicts = await self._get_participant_conflicts(
                participant.id, participant.type, start_time, end_time, exclude_hearing_id
            )

            for conflict in participant_conflicts:
                overlap = self._calculate_overlap(
                    start_time, end_time,
                    conflict["conflict_start"], conflict["conflict_end"]
                )
                if overlap > 0:
                    conflicts.append(
                        ConflictDetail(
                            participant_type=participant.type,
                            participant_id=participant.id,
                            participant_name=participant.name or conflict.get("participant_name", ""),
                            conflicting_event=conflict["event_title"],
                            conflict_start=conflict["conflict_start"],
                            conflict_end=conflict["conflict_end"],
                            overlap_minutes=overlap
                        )
                    )
                    conflicting_participants.add(participant.id)
                    total_overlap += overlap

        result.has_conflicts = len(conflicts) > 0
        result.conflicts = conflicts
        result.conflicting_participants = list(conflicting_participants)
        result.total_overlap_minutes = total_overlap

        return result

    async def _get_participant_conflicts(
        self,
        participant_id: int,
        participant_type: ParticipantType,
        start_time: datetime,
        end_time: datetime,
        exclude_hearing_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        conflicts = []

        if participant_type == ParticipantType.JUDGE:
            judge_stmt = select(Judge).where(Judge.id == participant_id).options(selectinload(Judge.user))
            judge_result = await self.db.execute(judge_stmt)
            judge = judge_result.scalar_one_or_none()

            if judge:
                calendar_stmt = select(CalendarEvent).where(
                    and_(
                        CalendarEvent.judge_id == participant_id,
                        CalendarEvent.status != "cancelled",
                        CalendarEvent.start_time < end_time,
                        CalendarEvent.end_time > start_time
                    )
                )
                calendar_result = await self.db.execute(calendar_stmt)
                for event in calendar_result.scalars().all():
                    conflicts.append({
                        "event_title": event.title,
                        "conflict_start": event.start_time,
                        "conflict_end": event.end_time,
                        "participant_name": judge.user.full_name if judge.user else ""
                    })

        hearing_stmt = select(Hearing).where(
            and_(
                Hearing.status.in_(["scheduled", "confirmed", "in_progress"]),
                Hearing.start_time < end_time,
                Hearing.end_time > start_time
            )
        )

        if exclude_hearing_id:
            hearing_stmt = hearing_stmt.where(Hearing.id != exclude_hearing_id)

        if participant_type == ParticipantType.JUDGE:
            hearing_stmt = hearing_stmt.where(Hearing.judge_id == participant_id)

        hearing_result = await self.db.execute(hearing_stmt)
        for hearing in hearing_result.scalars().all():
            case_stmt = select(Case).where(Case.id == hearing.case_id)
            case_result = await self.db.execute(case_stmt)
            case = case_result.scalar_one_or_none()

            if participant_type != ParticipantType.JUDGE:
                participants_list = []
                if participant_type == ParticipantType.PROSECUTOR:
                    participants_list = hearing.prosecutors or []
                elif participant_type == ParticipantType.DEFENSE_ATTORNEY:
                    participants_list = hearing.defense_attorneys or []
                elif participant_type == ParticipantType.PARTY:
                    participants_list = hearing.parties or []

                participant_in_hearing = any(
                    p.get("id") == participant_id for p in participants_list
                )
                if not participant_in_hearing:
                    continue

            conflicts.append({
                "event_title": f"庭审: {case.case_number if case else '未知案件'}",
                "conflict_start": hearing.start_time,
                "conflict_end": hearing.end_time,
                "participant_name": ""
            })

        return conflicts

    def _calculate_overlap(
        self,
        start1: datetime, end1: datetime,
        start2: datetime, end2: datetime
    ) -> int:
        overlap_start = max(start1, start2)
        overlap_end = min(end1, end2)
        if overlap_start < overlap_end:
            return int((overlap_end - overlap_start).total_seconds() / 60)
        return 0

    async def check_courtroom_availability(
        self,
        courtroom_id: int,
        start_time: datetime,
        end_time: datetime,
        exclude_hearing_id: Optional[int] = None,
        exclude_booking_id: Optional[int] = None
    ) -> Tuple[bool, List[Dict[str, Any]]]:
        courtroom_stmt = select(Courtroom).where(
            and_(
                Courtroom.id == courtroom_id,
                Courtroom.is_active == True
            )
        )
        courtroom_result = await self.db.execute(courtroom_stmt)
        courtroom = courtroom_result.scalar_one_or_none()

        if not courtroom:
            return False, [{"reason": "法庭不存在"}]

        if courtroom.status == CourtroomStatus.MAINTENANCE:
            return False, [{"reason": "法庭正在维护中"}]

        conflicts = []

        booking_stmt = select(CourtroomBooking).where(
            and_(
                CourtroomBooking.courtroom_id == courtroom_id,
                CourtroomBooking.status == "confirmed",
                CourtroomBooking.start_time < end_time,
                CourtroomBooking.end_time > start_time
            )
        )
        if exclude_booking_id:
            booking_stmt = booking_stmt.where(CourtroomBooking.id != exclude_booking_id)

        booking_result = await self.db.execute(booking_stmt)
        for booking in booking_result.scalars().all():
            if exclude_hearing_id and booking.hearing_id == exclude_hearing_id:
                continue
            conflicts.append({
                "type": "booking",
                "booking_id": booking.id,
                "title": booking.title,
                "start_time": booking.start_time,
                "end_time": booking.end_time
            })

        hearing_stmt = select(Hearing).where(
            and_(
                Hearing.courtroom_id == courtroom_id,
                Hearing.status.in_(["scheduled", "confirmed", "in_progress"]),
                Hearing.start_time < end_time,
                Hearing.end_time > start_time
            )
        )
        if exclude_hearing_id:
            hearing_stmt = hearing_stmt.where(Hearing.id != exclude_hearing_id)

        hearing_result = await self.db.execute(hearing_stmt)
        for hearing in hearing_result.scalars().all():
            conflicts.append({
                "type": "hearing",
                "hearing_id": hearing.id,
                "title": f"庭审 #{hearing.hearing_number}",
                "start_time": hearing.start_time,
                "end_time": hearing.end_time
            })

        is_available = len(conflicts) == 0
        return is_available, conflicts

    async def get_available_courtrooms(
        self,
        request: CourtroomAvailabilityRequest
    ) -> List[CourtroomAvailabilityResponse]:
        stmt = select(Courtroom).where(Courtroom.is_active == True)

        if request.courtroom_id:
            stmt = stmt.where(Courtroom.id == request.courtroom_id)
        if request.building:
            stmt = stmt.where(Courtroom.building == request.building)
        if request.min_capacity:
            stmt = stmt.where(Courtroom.capacity >= request.min_capacity)
        if request.require_recording:
            stmt = stmt.where(Courtroom.has_recording == True)
        if request.require_live_broadcast:
            stmt = stmt.where(Courtroom.has_live_broadcast == True)
        if request.require_video_conference:
            stmt = stmt.where(Courtroom.has_video_conference == True)

        stmt = stmt.where(Courtroom.status != CourtroomStatus.MAINTENANCE)

        result = await self.db.execute(stmt)
        courtrooms = result.scalars().all()

        availability_list = []
        for courtroom in courtrooms:
            is_available, conflicts = await self.check_courtroom_availability(
                courtroom.id, request.start_time, request.end_time
            )
            availability_list.append(
                CourtroomAvailabilityResponse(
                    courtroom_id=courtroom.id,
                    courtroom_name=courtroom.name,
                    is_available=is_available,
                    conflicting_bookings=conflicts
                )
            )

        return availability_list

    async def recommend_times(
        self,
        request: TimeRecommendationRequest
    ) -> List[RecommendedTimeSlot]:
        case_stmt = select(Case).where(Case.id == request.case_id)
        case_result = await self.db.execute(case_stmt)
        case = case_result.scalar_one_or_none()

        if not case:
            raise ValueError(f"案件 {request.case_id} 不存在")

        start_date = request.preferred_date or request.date_range_start or date.today()
        end_date = request.date_range_end or (start_date + timedelta(days=14))

        if request.preferred_date:
            end_date = start_date

        available_slots: List[RecommendedTimeSlot] = []

        current_date = start_date
        while current_date <= end_date:
            if current_date.weekday() >= 5:
                current_date += timedelta(days=1)
                continue

            day_slots = self._generate_daily_time_slots(
                current_date,
                request.duration_minutes,
                request.work_start_hour,
                request.work_end_hour,
                request.lunch_start_hour,
                request.lunch_end_hour
            )

            for slot_start, slot_end in day_slots:
                slot = await self._evaluate_time_slot(
                    slot_start, slot_end, request, case
                )
                if slot:
                    available_slots.append(slot)

            current_date += timedelta(days=1)

        available_slots.sort(key=lambda x: x.score, reverse=True)

        return available_slots[:request.top_n]

    def _generate_daily_time_slots(
        self,
        target_date: date,
        duration_minutes: int,
        work_start_hour: int,
        work_end_hour: int,
        lunch_start_hour: int,
        lunch_end_hour: int
    ) -> List[Tuple[datetime, datetime]]:
        slots = []
        duration = timedelta(minutes=duration_minutes)
        interval = timedelta(minutes=30)

        work_start = datetime.combine(target_date, time(hour=work_start_hour))
        lunch_start = datetime.combine(target_date, time(hour=lunch_start_hour))
        lunch_end = datetime.combine(target_date, time(hour=lunch_end_hour))
        work_end = datetime.combine(target_date, time(hour=work_end_hour))

        current = work_start
        while current + duration <= lunch_start:
            slots.append((current, current + duration))
            current += interval

        current = lunch_end
        while current + duration <= work_end:
            slots.append((current, current + duration))
            current += interval

        return slots

    async def _evaluate_time_slot(
        self,
        start_time: datetime,
        end_time: datetime,
        request: TimeRecommendationRequest,
        case: Case
    ) -> Optional[RecommendedTimeSlot]:
        conflict_result = await self.detect_conflicts(
            start_time, end_time,
            judge_id=request.judge_id,
            prosecutors=request.prosecutors,
            defense_attorneys=request.defense_attorneys,
            parties=request.parties
        )

        if conflict_result.has_conflicts:
            return None

        best_courtroom = await self._find_best_courtroom(
            start_time, end_time, request.preferred_courtroom_ids,
            request.complexity
        )

        if not best_courtroom:
            return None

        priority_score = self._calculate_priority_score(request.priority, start_time)
        complexity_score = self._calculate_complexity_score(
            request.complexity, start_time, request.duration_minutes
        )

        base_score = (priority_score * 0.4 + complexity_score * 0.3) * 100
        availability_score = 60 if best_courtroom else 0
        if request.preferred_courtroom_ids and best_courtroom.id in request.preferred_courtroom_ids:
            availability_score += 40
        else:
            availability_score += 20

        total_score = base_score * 0.6 + availability_score * 0.4

        reason = self._generate_recommendation_reason(
            priority_score, complexity_score, best_courtroom,
            request.preferred_courtroom_ids
        )

        return RecommendedTimeSlot(
            start_time=start_time,
            end_time=end_time,
            score=round(total_score, 2),
            priority_score=round(priority_score, 4),
            complexity_score=round(complexity_score, 4),
            courtroom_available=True,
            all_participants_available=True,
            courtroom_id=best_courtroom.id,
            courtroom_name=best_courtroom.name,
            reason=reason
        )

    async def _find_best_courtroom(
        self,
        start_time: datetime,
        end_time: datetime,
        preferred_ids: List[int],
        complexity: CaseComplexity
    ) -> Optional[Courtroom]:
        stmt = select(Courtroom).where(
            and_(
                Courtroom.is_active == True,
                Courtroom.status != CourtroomStatus.MAINTENANCE
            )
        )

        if complexity in [CaseComplexity.COMPLEX, CaseComplexity.VERY_COMPLEX]:
            stmt = stmt.where(Courtroom.has_recording == True)

        result = await self.db.execute(stmt)
        all_courtrooms = result.scalars().all()

        available_courtrooms = []
        for courtroom in all_courtrooms:
            is_available, _ = await self.check_courtroom_availability(
                courtroom.id, start_time, end_time
            )
            if is_available:
                available_courtrooms.append(courtroom)

        if not available_courtrooms:
            return None

        for cr in available_courtrooms:
            if cr.id in preferred_ids:
                return cr

        return available_courtrooms[0]

    def _calculate_priority_score(
        self, priority: CasePriority, slot_start: datetime
    ) -> float:
        priority_weights = {
            CasePriority.EMERGENCY: 1.0,
            CasePriority.URGENT: 0.85,
            CasePriority.HIGH: 0.7,
            CasePriority.NORMAL: 0.5,
            CasePriority.LOW: 0.3
        }

        base = priority_weights.get(priority, 0.5)

        days_ahead = (slot_start.date() - date.today()).days
        if days_ahead < 0:
            return 0
        elif days_ahead <= 1:
            time_factor = 1.0
        elif days_ahead <= 3:
            time_factor = 0.9
        elif days_ahead <= 7:
            time_factor = 0.8
        elif days_ahead <= 14:
            time_factor = 0.6
        else:
            time_factor = 0.4

        return base * time_factor

    def _calculate_complexity_score(
        self,
        complexity: CaseComplexity,
        slot_start: datetime,
        duration_minutes: int
    ) -> float:
        complexity_weights = {
            CaseComplexity.VERY_COMPLEX: 1.0,
            CaseComplexity.COMPLEX: 0.8,
            CaseComplexity.STANDARD: 0.6,
            CaseComplexity.SIMPLE: 0.4
        }

        base = complexity_weights.get(complexity, 0.6)

        hour = slot_start.hour
        if 9 <= hour < 11:
            time_factor = 1.0
        elif 14 <= hour < 16:
            time_factor = 0.9
        elif 11 <= hour < 12 or 16 <= hour < 18:
            time_factor = 0.7
        else:
            time_factor = 0.5

        duration_factor = min(duration_minutes / 180, 1.0)

        return base * 0.5 + time_factor * 0.3 + duration_factor * 0.2

    def _generate_recommendation_reason(
        self,
        priority_score: float,
        complexity_score: float,
        courtroom: Courtroom,
        preferred_ids: List[int]
    ) -> str:
        reasons = []

        if priority_score >= 0.7:
            reasons.append("优先级匹配度高")
        elif priority_score >= 0.5:
            reasons.append("优先级匹配良好")

        if complexity_score >= 0.7:
            reasons.append("案件复杂度适配")

        if courtroom.id in preferred_ids:
            reasons.append("使用首选法庭")

        if courtroom.has_recording:
            reasons.append("支持录音录像")
        if courtroom.has_live_broadcast:
            reasons.append("支持直播")
        if courtroom.has_video_conference:
            reasons.append("支持视频会议")

        return "；".join(reasons) if reasons else "所有参与者及法庭均可用"

    async def schedule_hearing(
        self,
        request: HearingScheduleRequest,
        created_by: int
    ) -> Dict[str, Any]:
        case_stmt = select(Case).where(Case.id == request.case_id)
        case_result = await self.db.execute(case_stmt)
        case = case_result.scalar_one_or_none()

        if not case:
            raise ValueError(f"案件 {request.case_id} 不存在")

        conflict_result = None
        if request.auto_detect_conflicts:
            conflict_result = await self.detect_conflicts(
                request.start_time, request.end_time,
                judge_id=request.judge_id,
                prosecutors=request.prosecutors,
                defense_attorneys=request.defense_attorneys,
                parties=request.parties
            )

        courtroom_available = True
        courtroom_conflicts = []
        if request.check_courtroom_availability and request.courtroom_id:
            courtroom_available, courtroom_conflicts = await self.check_courtroom_availability(
                request.courtroom_id, request.start_time, request.end_time
            )

        if request.auto_recommend and (
            (conflict_result and conflict_result.has_conflicts) or
            not courtroom_available
        ):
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
                priority=request.priority or case.priority,
                complexity=request.complexity or case.complexity,
                preferred_courtroom_ids=[request.courtroom_id] if request.courtroom_id else []
            )
            recommendations = await self.recommend_times(recommend_request)

            return {
                "success": False,
                "has_conflicts": conflict_result.has_conflicts if conflict_result else True,
                "conflict_result": conflict_result,
                "courtroom_available": courtroom_available,
                "courtroom_conflicts": courtroom_conflicts,
                "recommendations": recommendations,
                "message": "检测到冲突，已生成推荐时间"
            }

        hearing = Hearing(
            case_id=request.case_id,
            hearing_number=f"HT{datetime.now().strftime('%Y%m%d')}{uuid.uuid4().hex[:4].upper()}",
            hearing_type=request.hearing_type,
            status=HearingStatus.SCHEDULED,
            courtroom_id=request.courtroom_id,
            start_time=request.start_time,
            end_time=request.end_time,
            duration_minutes=request.duration_minutes,
            judge_id=request.judge_id,
            prosecutors=[p.model_dump() for p in request.prosecutors],
            defense_attorneys=[p.model_dump() for p in request.defense_attorneys],
            parties=[p.model_dump() for p in request.parties],
            witnesses=[p.model_dump() for p in request.witnesses],
            experts=[p.model_dump() for p in request.experts],
            has_conflicts=conflict_result.has_conflicts if conflict_result else False,
            conflict_details=[c.model_dump(mode='json') for c in conflict_result.conflicts] if conflict_result else None,
            agenda=request.agenda,
            preparation_notes=request.preparation_notes,
            is_public=request.is_public,
            restriction_reason=request.restriction_reason,
            created_by=created_by
        )

        self.db.add(hearing)
        await self.db.flush()

        if request.courtroom_id and courtroom_available:
            booking = CourtroomBooking(
                courtroom_id=request.courtroom_id,
                hearing_id=hearing.id,
                booking_type="hearing",
                title=f"{case.case_number} - {request.hearing_type}",
                start_time=request.start_time,
                end_time=request.end_time,
                booked_by=created_by,
                status="confirmed"
            )
            self.db.add(booking)

        if request.judge_id:
            calendar_event = CalendarEvent(
                judge_id=request.judge_id,
                event_type="hearing",
                title=f"庭审: {case.case_number}",
                description=f"{request.hearing_type} - {case.title}",
                start_time=request.start_time,
                end_time=request.end_time,
                case_id=request.case_id,
                status="confirmed"
            )
            self.db.add(calendar_event)

        await self.db.commit()
        await self.db.refresh(hearing)

        return {
            "success": True,
            "hearing": hearing,
            "has_conflicts": conflict_result.has_conflicts if conflict_result else False,
            "conflict_result": conflict_result,
            "courtroom_available": courtroom_available,
            "message": "排期成功" if not conflict_result or not conflict_result.has_conflicts else "排期成功但存在冲突"
        }

    async def confirm_hearing(
        self,
        hearing_id: int,
        confirmed_by: int,
        lock_courtroom: bool = True
    ) -> Hearing:
        stmt = select(Hearing).where(Hearing.id == hearing_id)
        result = await self.db.execute(stmt)
        hearing = result.scalar_one_or_none()

        if not hearing:
            raise ValueError(f"庭审 {hearing_id} 不存在")

        if hearing.status == HearingStatus.CONFIRMED:
            return hearing

        conflict_result = await self.detect_conflicts(
            hearing.start_time, hearing.end_time,
            judge_id=hearing.judge_id,
            exclude_hearing_id=hearing.id
        )

        if conflict_result.has_conflicts:
            hearing.has_conflicts = True
            hearing.conflict_details = [c.model_dump(mode='json') for c in conflict_result.conflicts]
            hearing.negotiation_status = "pending"
            raise ValueError("存在未解决的冲突，无法确认排期")

        hearing.status = HearingStatus.CONFIRMED
        hearing.negotiation_status = "confirmed"

        if hearing.courtroom_id and lock_courtroom:
            courtroom_stmt = select(Courtroom).where(Courtroom.id == hearing.courtroom_id)
            courtroom_result = await self.db.execute(courtroom_stmt)
            courtroom = courtroom_result.scalar_one_or_none()
            if courtroom:
                courtroom.status = CourtroomStatus.RESERVED

        await self.db.commit()
        await self.db.refresh(hearing)

        return hearing

    async def lock_courtroom(
        self,
        courtroom_id: int,
        start_time: datetime,
        end_time: datetime,
        reason: str,
        locked_by: int,
        lock_duration_minutes: int = 30
    ) -> Dict[str, Any]:
        is_available, conflicts = await self.check_courtroom_availability(
            courtroom_id, start_time, end_time
        )

        if not is_available:
            return {
                "success": False,
                "message": "法庭在该时段不可用",
                "conflicts": conflicts
            }

        lock_until = datetime.utcnow() + timedelta(minutes=lock_duration_minutes)

        booking = CourtroomBooking(
            courtroom_id=courtroom_id,
            booking_type="temporary_lock",
            title=f"临时锁定 - {reason}",
            start_time=start_time,
            end_time=end_time,
            booked_by=locked_by,
            status="pending"
        )

        self.db.add(booking)
        await self.db.commit()
        await self.db.refresh(booking)

        return {
            "success": True,
            "booking_id": booking.id,
            "lock_until": lock_until,
            "message": f"法庭已锁定，{lock_duration_minutes}分钟后自动释放"
        }

    async def create_negotiation(
        self,
        request: HearingNegotiationRequest
    ) -> HearingNegotiation:
        stmt = select(Hearing).where(Hearing.id == request.hearing_id)
        result = await self.db.execute(stmt)
        hearing = result.scalar_one_or_none()

        if not hearing:
            raise ValueError(f"庭审 {request.hearing_id} 不存在")

        negotiation = HearingNegotiation(
            hearing_id=request.hearing_id,
            sender_id=request.sender_id,
            recipient_ids=request.recipient_ids,
            message=request.message,
            proposed_times=[t.model_dump(mode='json') for t in request.proposed_times],
            response_deadline=request.response_deadline,
            status="pending"
        )

        self.db.add(negotiation)

        hearing.negotiation_status = "negotiating"

        await self.db.commit()
        await self.db.refresh(negotiation)

        return negotiation

    async def respond_to_negotiation(
        self,
        request: HearingNegotiationResponseRequest
    ) -> HearingNegotiation:
        stmt = select(HearingNegotiation).where(HearingNegotiation.id == request.negotiation_id)
        result = await self.db.execute(stmt)
        negotiation = result.scalar_one_or_none()

        if not negotiation:
            raise ValueError(f"协商记录 {request.negotiation_id} 不存在")

        if negotiation.status != "pending":
            raise ValueError("该协商已处理")

        negotiation.response = request.response
        negotiation.responded_by = request.responded_by
        negotiation.responded_at = datetime.utcnow()
        negotiation.status = "responded"

        if request.selected_time:
            negotiation.proposed_times = [request.selected_time.model_dump(mode='json')]

            hearing_stmt = select(Hearing).where(Hearing.id == negotiation.hearing_id)
            hearing_result = await self.db.execute(hearing_stmt)
            hearing = hearing_result.scalar_one_or_none()

            if hearing:
                hearing.start_time = request.selected_time.start_time
                hearing.end_time = request.selected_time.end_time
                hearing.negotiation_status = "resolved"

        await self.db.commit()
        await self.db.refresh(negotiation)

        return negotiation

    async def book_courtroom(
        self,
        request: CourtroomBookingRequest
    ) -> CourtroomBooking:
        is_available, conflicts = await self.check_courtroom_availability(
            request.courtroom_id, request.start_time, request.end_time,
            exclude_hearing_id=request.hearing_id
        )

        if not is_available:
            raise ValueError(f"法庭不可用，存在冲突: {conflicts}")

        booking = CourtroomBooking(
            courtroom_id=request.courtroom_id,
            hearing_id=request.hearing_id,
            booking_type=request.booking_type,
            title=request.title,
            start_time=request.start_time,
            end_time=request.end_time,
            booked_by=request.booked_by,
            is_recurring=request.is_recurring,
            status="confirmed"
        )

        self.db.add(booking)
        await self.db.commit()
        await self.db.refresh(booking)

        return booking

    async def cancel_booking(self, booking_id: int) -> None:
        stmt = select(CourtroomBooking).where(CourtroomBooking.id == booking_id)
        result = await self.db.execute(stmt)
        booking = result.scalar_one_or_none()

        if not booking:
            raise ValueError(f"预定 {booking_id} 不存在")

        booking.status = "cancelled"
        await self.db.commit()

    async def send_negotiation_reminder(
        self,
        hearing_id: int,
        conflict_details: List[ConflictDetail],
        proposed_times: List[TimeSlot]
    ) -> Dict[str, Any]:
        stmt = select(Hearing).where(Hearing.id == hearing_id)
        result = await self.db.execute(stmt)
        hearing = result.scalar_one_or_none()

        if not hearing:
            raise ValueError(f"庭审 {hearing_id} 不存在")

        participant_ids = set()
        participant_names = []

        for conflict in conflict_details:
            participant_ids.add(conflict.participant_id)
            participant_names.append(conflict.participant_name)

        case_stmt = select(Case).where(Case.id == hearing.case_id)
        case_result = await self.db.execute(case_stmt)
        case = case_result.scalar_one_or_none()

        case_number = case.case_number if case else "未知案件"

        proposed_times_str = "\n".join([
            f"  {i+1}. {t.start_time.strftime('%Y-%m-%d %H:%M')} - {t.end_time.strftime('%H:%M')}"
            for i, t in enumerate(proposed_times)
        ])

        message = (
            f"【庭审排期冲突提醒】\n"
            f"案件号: {case_number}\n"
            f"原排期时间: {hearing.start_time.strftime('%Y-%m-%d %H:%M')} - {hearing.end_time.strftime('%H:%M')}\n"
            f"冲突人员: {', '.join(participant_names)}\n\n"
            f"以下是系统推荐的可选时间，请在24小时内回复确认：\n"
            f"{proposed_times_str}\n\n"
            f"请尽快登录系统选择合适的时间。"
        )

        def _serialize_time(obj):
            if isinstance(obj, dict):
                return {k: _serialize_time(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [_serialize_time(v) for v in obj]
            elif isinstance(obj, (datetime, date, time)):
                return obj.isoformat()
            elif hasattr(obj, 'model_dump'):
                return obj.model_dump(mode='json')
            elif hasattr(obj, '__dict__'):
                return _serialize_time(obj.__dict__)
            else:
                return obj

        negotiation = HearingNegotiation(
            hearing_id=hearing_id,
            sender_id=1,
            recipient_ids=list(participant_ids),
            message=message,
            proposed_times=[_serialize_time(t) for t in proposed_times],
            response_deadline=datetime.utcnow() + timedelta(hours=24),
            status="pending"
        )

        self.db.add(negotiation)
        hearing.negotiation_status = "negotiating"
        await self.db.commit()

        return {
            "negotiation_id": negotiation.id,
            "recipient_count": len(participant_ids),
            "message": message,
            "proposed_times_count": len(proposed_times)
        }
