from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime

from app.core.database import get_db
from app.models.judgment import JudgmentStatus
from app.models.user import User
from app.schemas.judgment import (
    JudgmentDraftCreate, JudgmentDraftUpdate, JudgmentResponse, JudgmentListResponse,
    JudgmentQualityCheckRequest, QualityCheckResult,
    LawValidationResult, CaseConsistencyResult, DeviationDetectionResult,
    SeniorReviewRequest, JudgmentApprovalRequest,
    AsyncTaskResponse, JudgmentQualityReviewResponse
)
from app.core.security import get_current_user
from app.services.judgment_service import JudgmentService
from app.tasks.judgment_tasks import (
    validate_laws_async,
    compare_with_similar_cases_async,
    full_quality_check_async
)

router = APIRouter(prefix="/judgments", tags=["judgments"])


async def get_judgment_service(db: AsyncSession = Depends(get_db)) -> JudgmentService:
    return JudgmentService(db)


async def enrich_judgment_response(judgment, db: AsyncSession):
    response = JudgmentResponse.model_validate(judgment)
    
    user_fields = [
        ("drafted_by", "drafted_by_name"),
        ("quality_checked_by", "quality_checked_by_name"),
        ("reviewed_by", "reviewed_by_name"),
        ("senior_reviewed_by", "senior_reviewed_by_name"),
        ("approved_by", "approved_by_name")
    ]
    
    for field_id, field_name in user_fields:
        user_id = getattr(judgment, field_id)
        if user_id:
            user = await db.get(User, user_id)
            if user:
                setattr(response, field_name, user.full_name)
    
    return response


@router.post("/drafts", response_model=JudgmentResponse, status_code=201)
async def create_draft(
    request: JudgmentDraftCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    try:
        judgment = await service.create_draft(request, created_by=current_user.id)
        await db.commit()
        await db.refresh(judgment)
        return await enrich_judgment_response(judgment, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建草稿失败: {str(e)}")


@router.put("/drafts/{judgment_id}", response_model=JudgmentResponse)
async def update_draft(
    judgment_id: int,
    request: JudgmentDraftUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        updated = await service.update_draft(judgment_id, request)
        await db.commit()
        await db.refresh(updated)
        return await enrich_judgment_response(updated, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新草稿失败: {str(e)}")


@router.post("/{judgment_id}/validate-laws", response_model=LawValidationResult)
async def validate_laws(
    judgment_id: int,
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        result = await service.validate_laws(judgment_id)
        await db.commit()
        return result
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"法规校验失败: {str(e)}")


@router.post("/{judgment_id}/validate-laws/async", response_model=AsyncTaskResponse)
async def validate_laws_async_endpoint(
    judgment_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    task = validate_laws_async.delay(judgment_id)
    
    return AsyncTaskResponse(
        task_id=task.id,
        task_type="law_validation",
        status="pending",
        judgment_id=judgment_id,
        created_at=datetime.utcnow()
    )


@router.post("/{judgment_id}/compare-cases", response_model=CaseConsistencyResult)
async def compare_with_similar_cases(
    judgment_id: int,
    max_results: int = Query(10, ge=1, le=50, description="最大相似案例数量"),
    min_similarity: float = Query(0.6, ge=0, le=1, description="最小相似度阈值"),
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        result = await service.compare_with_similar_cases(judgment_id)
        await db.commit()
        return result
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"类案比对失败: {str(e)}")


@router.post("/{judgment_id}/compare-cases/async", response_model=AsyncTaskResponse)
async def compare_with_similar_cases_async_endpoint(
    judgment_id: int,
    max_results: int = Query(10, ge=1, le=50, description="最大相似案例数量"),
    min_similarity: float = Query(0.6, ge=0, le=1, description="最小相似度阈值"),
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    task = compare_with_similar_cases_async.delay(judgment_id, max_results, min_similarity)
    
    return AsyncTaskResponse(
        task_id=task.id,
        task_type="case_comparison",
        status="pending",
        judgment_id=judgment_id,
        created_at=datetime.utcnow()
    )


@router.post("/{judgment_id}/detect-deviation", response_model=DeviationDetectionResult)
async def detect_deviation(
    judgment_id: int,
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        result = await service.detect_deviation(judgment_id)
        await db.commit()
        return result
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"偏差检测失败: {str(e)}")


@router.post("/{judgment_id}/quality-check", response_model=QualityCheckResult)
async def quality_check(
    judgment_id: int,
    request: JudgmentQualityCheckRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        request.judgment_id = judgment_id
        result = await service.check_quality(judgment_id, request, checked_by=current_user.id)
        await db.commit()
        return result
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"质量检查失败: {str(e)}")


@router.post("/{judgment_id}/quality-check/async", response_model=AsyncTaskResponse)
async def quality_check_async(
    judgment_id: int,
    check_format: bool = Query(True, description="检查格式"),
    check_law_accuracy: bool = Query(True, description="检查法律准确性"),
    check_logic: bool = Query(True, description="检查逻辑性"),
    check_reasoning: bool = Query(True, description="检查说理性"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    task = full_quality_check_async.delay(judgment_id, current_user.id)
    
    return AsyncTaskResponse(
        task_id=task.id,
        task_type="full_quality_check",
        status="pending",
        judgment_id=judgment_id,
        created_at=datetime.utcnow()
    )


@router.post("/{judgment_id}/submit-review", response_model=JudgmentResponse)
async def submit_for_review(
    judgment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        updated = await service.submit_for_review(judgment_id, reviewer_id=current_user.id)
        await db.commit()
        await db.refresh(updated)
        return await enrich_judgment_response(updated, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"提交复审失败: {str(e)}")


@router.post("/{judgment_id}/review", response_model=JudgmentResponse)
async def process_review(
    judgment_id: int,
    request: SeniorReviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        request.judgment_id = judgment_id
        updated = await service.process_review(
            judgment_id=judgment_id,
            reviewer_id=current_user.id,
            review_comments=request.review_comments or "",
            is_approved=request.is_approved
        )
        await db.commit()
        await db.refresh(updated)
        return await enrich_judgment_response(updated, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"复审处理失败: {str(e)}")


@router.post("/{judgment_id}/approve", response_model=JudgmentResponse)
async def approve_judgment(
    judgment_id: int,
    request: JudgmentApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    try:
        request.judgment_id = judgment_id
        if not request.is_approved:
            raise HTTPException(status_code=400, detail="审核必须通过或使用复审接口")
        
        updated = await service.approve_judgment(
            judgment_id=judgment_id,
            approver_id=current_user.id,
            approval_comments=request.approval_comments
        )
        await db.commit()
        await db.refresh(updated)
        return await enrich_judgment_response(updated, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"审核失败: {str(e)}")


@router.get("", response_model=JudgmentListResponse)
async def get_judgments(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    status: Optional[str] = Query(None, description="判决书状态"),
    case_id: Optional[int] = Query(None, description="关联案件ID"),
    drafted_by: Optional[int] = Query(None, description="起草人ID"),
    needs_senior_review: Optional[bool] = Query(None, description="是否需要资深法官复审"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_judgment_list(
        skip=skip,
        limit=page_size,
        status=status,
        case_id=case_id,
        drafted_by=drafted_by,
        needs_senior_review=needs_senior_review,
        keyword=keyword
    )
    
    response_items = [await enrich_judgment_response(item, db) for item in items]
    
    return JudgmentListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/{judgment_id}", response_model=JudgmentResponse)
async def get_judgment(
    judgment_id: int,
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    return await enrich_judgment_response(judgment, db)


@router.get("/{judgment_id}/quality-reviews", response_model=List[JudgmentQualityReviewResponse])
async def get_judgment_quality_reviews(
    judgment_id: int,
    db: AsyncSession = Depends(get_db),
    service: JudgmentService = Depends(get_judgment_service)
):
    from app.models.judgment import JudgmentQualityReview
    from sqlalchemy import select
    
    judgment = await service.get_judgment_detail(judgment_id)
    if not judgment:
        raise HTTPException(status_code=404, detail="判决书不存在")
    
    stmt = (
        select(JudgmentQualityReview)
        .where(JudgmentQualityReview.judgment_id == judgment_id)
        .order_by(JudgmentQualityReview.reviewed_at.desc())
    )
    result = await db.execute(stmt)
    reviews = result.scalars().all()
    
    response_list = []
    for review in reviews:
        resp = JudgmentQualityReviewResponse.model_validate(review)
        if review.reviewer_id:
            user = await db.get(User, review.reviewer_id)
            if user:
                resp.reviewer_name = user.full_name
        response_list.append(resp)
    
    return response_list


@router.get("/tasks/{task_id}")
async def get_task_status(
    task_id: str,
    task_type: str = Query(..., description="任务类型: law_validation/case_comparison/full_quality_check")
):
    from celery.result import AsyncResult
    
    try:
        if task_type == "law_validation":
            result = AsyncResult(task_id, app=validate_laws_async)
        elif task_type == "case_comparison":
            result = AsyncResult(task_id, app=compare_with_similar_cases_async)
        elif task_type == "full_quality_check":
            result = AsyncResult(task_id, app=full_quality_check_async)
        else:
            raise HTTPException(status_code=400, detail="无效的任务类型")
        
        return {
            "task_id": task_id,
            "task_type": task_type,
            "status": result.status,
            "result": result.result if result.ready() else None,
            "ready": result.ready(),
            "successful": result.successful() if result.ready() else None,
            "failed": result.failed() if result.ready() else None
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取任务状态失败: {str(e)}")
