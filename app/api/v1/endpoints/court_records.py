from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.database import get_db
from app.models.hearing import CourtRecord
from app.schemas.court_record import (
    CourtRecordCreate, CourtRecordUpdate,
    CourtRecordListItem, CourtRecordDetail,
    CourtRecordListResponse, CourtRecordStatus,
    ASRUploadRequest, ASRProcessingResponse,
    TranscriptUpdateRequest, ComparisonRequest,
    ComparisonResult, ReviewRequest, FinalizeRequest,
    KeyDifferenceStats, DifferenceCategory, DifferenceSeverity
)
from app.services.court_record_service import CourtRecordService

router = APIRouter(prefix="/court-records", tags=["court_records"])


@router.post("", response_model=CourtRecordDetail, status_code=status.HTTP_201_CREATED)
async def create_court_record(
    request: CourtRecordCreate,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        record = await service.create_record(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await service.get_record_detail(record.id)


@router.get("", response_model=CourtRecordListResponse)
async def get_court_records(
    case_id: Optional[int] = None,
    hearing_id: Optional[int] = None,
    status: Optional[CourtRecordStatus] = None,
    needs_review: Optional[bool] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)
    total, items = await service.list_records(
        case_id=case_id,
        hearing_id=hearing_id,
        status=status.value if status else None,
        needs_review=needs_review,
        skip=skip,
        limit=limit
    )

    return CourtRecordListResponse(
        total=total,
        items=[CourtRecordListItem.model_validate(item) for item in items]
    )


@router.get("/{record_id}", response_model=CourtRecordDetail)
async def get_court_record(
    record_id: int,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)
    record = await service.get_record_detail(record_id)

    if not record:
        raise HTTPException(status_code=404, detail="庭审记录不存在")

    return record


@router.put("/{record_id}", response_model=CourtRecordDetail)
async def update_court_record(
    record_id: int,
    request: CourtRecordUpdate,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        await service.update_record(record_id, request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await service.get_record_detail(record_id)


@router.post("/asr/upload", response_model=ASRProcessingResponse)
async def upload_asr_result(
    request: ASRUploadRequest,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        result = await service.process_asr(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return result


@router.post("/{record_id}/transcript", response_model=CourtRecordDetail)
async def update_transcript(
    record_id: int,
    request: TranscriptUpdateRequest,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        await service.update_transcript(
            record_id=record_id,
            transcript_text=request.transcript_text,
            edited_by=request.edited_by
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await service.get_record_detail(record_id)


@router.post("/{record_id}/compare", response_model=ComparisonResult)
async def compare_transcripts(
    record_id: int,
    auto_mark_key_differences: bool = Query(True, description="是否自动标记关键差异"),
    threshold: float = Query(0.8, ge=0.0, le=1.0, description="相似度阈值"),
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        comparison_request = ComparisonRequest(
            record_id=record_id,
            auto_mark_key_differences=auto_mark_key_differences,
            threshold=threshold
        )
        result = await service.compare_transcripts(comparison_request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return result


@router.post("/{record_id}/review", response_model=CourtRecordDetail)
async def review_record(
    record_id: int,
    reviewer_id: int = Query(..., description="复核人ID"),
    review_notes: Optional[str] = Query(None, description="复核备注"),
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        review_request = ReviewRequest(
            record_id=record_id,
            reviewer_id=reviewer_id,
            review_notes=review_notes
        )
        await service.process_review(review_request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await service.get_record_detail(record_id)


@router.post("/{record_id}/finalize", response_model=CourtRecordDetail)
async def finalize_record(
    record_id: int,
    finalized_by: int = Query(..., description="定稿人ID"),
    final_notes: Optional[str] = Query(None, description="定稿备注"),
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)

    try:
        finalize_request = FinalizeRequest(
            record_id=record_id,
            finalized_by=finalized_by,
            final_notes=final_notes
        )
        await service.finalize_record(finalize_request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await service.get_record_detail(record_id)


@router.get("/{record_id}/differences/highlight")
async def get_differences_with_highlight(
    record_id: int,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)
    record = await service.get_record(record_id)

    if not record:
        raise HTTPException(status_code=404, detail="庭审记录不存在")

    if not record.differences:
        return {
            "record_id": record_id,
            "asr_text": record.asr_text,
            "transcript_text": record.manual_transcript,
            "differences": [],
            "highlighted_asr": record.asr_text,
            "highlighted_transcript": record.manual_transcript
        }

    highlighted_asr = record.asr_text or ""
    highlighted_transcript = record.manual_transcript or ""

    diffs = sorted(
        record.differences,
        key=lambda d: d["highlight"]["asr_start"] if d["highlight"]["asr_start"] > 0 else d["highlight"]["transcript_start"],
        reverse=True
    )

    for diff in diffs:
        highlight = diff["highlight"]
        if highlight["asr_start"] >= 0 and highlight["asr_end"] > highlight["asr_start"]:
            marker_start = f'[DIFF:{diff["id"]}:START]'
            marker_end = f'[DIFF:{diff["id"]}:END]'
            highlighted_asr = (
                highlighted_asr[:highlight["asr_start"]]
                + marker_start
                + highlighted_asr[highlight["asr_start"]:highlight["asr_end"]]
                + marker_end
                + highlighted_asr[highlight["asr_end"]:]
            )

        if highlight["transcript_start"] >= 0 and highlight["transcript_end"] > highlight["transcript_start"]:
            marker_start = f'[DIFF:{diff["id"]}:START]'
            marker_end = f'[DIFF:{diff["id"]}:END]'
            highlighted_transcript = (
                highlighted_transcript[:highlight["transcript_start"]]
                + marker_start
                + highlighted_transcript[highlight["transcript_start"]:highlight["transcript_end"]]
                + marker_end
                + highlighted_transcript[highlight["transcript_end"]:]
            )

    return {
        "record_id": record_id,
        "asr_text": record.asr_text,
        "transcript_text": record.manual_transcript,
        "differences": record.differences,
        "highlighted_asr": highlighted_asr,
        "highlighted_transcript": highlighted_transcript
    }


@router.get("/{record_id}/key-differences")
async def get_key_differences(
    record_id: int,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)
    record = await service.get_record(record_id)

    if not record:
        raise HTTPException(status_code=404, detail="庭审记录不存在")

    if not record.differences:
        return {
            "record_id": record_id,
            "has_key_differences": False,
            "key_differences": [],
            "stats": []
        }

    key_diffs = [d for d in record.differences if d.get("is_key_difference", False)]

    stats = []
    for category in [
        DifferenceCategory.CLAIM,
        DifferenceCategory.FACT_FINDING,
        DifferenceCategory.EVIDENCE_ADMISSION,
        DifferenceCategory.LAW_APPLICATION,
        DifferenceCategory.JUDGMENT_MAIN
    ]:
        category_diffs = [d for d in record.differences if d["category"] == category.value]
        severity_counts = {}
        for severity in DifferenceSeverity:
            severity_counts[severity] = len(
                [d for d in category_diffs if d["severity"] == severity.value]
            )

        stats.append(KeyDifferenceStats(
            category=category,
            count=len(category_diffs),
            severity_levels=severity_counts
        ))

    return {
        "record_id": record_id,
        "has_key_differences": len(key_diffs) > 0,
        "key_difference_count": len(key_diffs),
        "key_differences": key_diffs,
        "stats": stats
    }


@router.get("/statistics/overview")
async def get_court_record_statistics(
    case_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(CourtRecord)
    if case_id:
        stmt = stmt.where(CourtRecord.case_id == case_id)

    result = await db.execute(stmt)
    records = result.scalars().all()

    total = len(records)
    status_counts = {}
    for status in CourtRecordStatus:
        status_counts[status.value] = len(
            [r for r in records if r.status == status.value]
        )

    needs_review_count = len([r for r in records if r.needs_review])
    finalized_count = len([r for r in records if r.status == "finalized"])
    total_differences = sum(r.difference_count or 0 for r in records)

    stmt = select(func.count()).select_from(
        select(CourtRecord).where(CourtRecord.difference_count > 5).subquery()
    )
    if case_id:
        stmt = stmt.where(CourtRecord.case_id == case_id)
    result = await db.execute(stmt)
    auto_marked_count = result.scalar() or 0

    return {
        "total_records": total,
        "status_distribution": status_counts,
        "needs_review_count": needs_review_count,
        "finalized_count": finalized_count,
        "finalization_rate": round(finalized_count / total, 4) if total > 0 else 0,
        "total_differences_found": total_differences,
        "auto_marked_for_review": auto_marked_count,
        "avg_differences_per_record": round(total_differences / total, 2) if total > 0 else 0
    }


@router.delete("/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_court_record(
    record_id: int,
    db: AsyncSession = Depends(get_db)
):
    service = CourtRecordService(db)
    record = await service.get_record(record_id)

    if not record:
        raise HTTPException(status_code=404, detail="庭审记录不存在")

    await db.delete(record)
    await db.commit()
