from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.case import CaseStatus, CaseType, CaseRiskLevel, CaseComplexity, CasePriority
from app.models.user import User, Judge
from app.schemas.case import (
    CaseFilingRequest, CaseResponse, CaseListResponse,
    AssignmentRequest, AssignmentResult, StatusChangeRequest,
    ComplexityAssessmentRequest, ComplexityAssessmentResult,
    RiskAssessmentRequest, RiskAssessmentResult,
    UrgencyAssessmentRequest, UrgencyAssessmentResult,
    DurationPredictionRequest, DurationPredictionResult,
    CaseStatusHistoryResponse
)
from app.core.security import get_current_user
from app.services.case_service import CaseService


router = APIRouter(prefix="/cases", tags=["cases"])


async def get_case_service(db: AsyncSession = Depends(get_db)) -> CaseService:
    return CaseService(db)


async def enrich_case_response(case, db: AsyncSession):
    response = CaseResponse.model_validate(case)
    
    if case.judge_id:
        judge = await db.get(Judge, case.judge_id)
        if judge:
            user = await db.get(User, judge.user_id)
            if user:
                response.judge_name = user.full_name
    
    if case.created_by:
        creator = await db.get(User, case.created_by)
        if creator:
            response.creator_name = creator.full_name
    
    return response


@router.post("/file", response_model=CaseResponse, status_code=201)
async def file_case(
    request: CaseFilingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CaseService = Depends(get_case_service)
):
    try:
        case = await service.process_filing(request, created_by=current_user.id)
        await db.commit()
        await db.refresh(case)
        return await enrich_case_response(case, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"立案失败: {str(e)}")


@router.get("", response_model=CaseListResponse)
async def get_cases(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    status: Optional[CaseStatus] = Query(None, description="案件状态"),
    case_type: Optional[CaseType] = Query(None, description="案件类型"),
    risk_level: Optional[CaseRiskLevel] = Query(None, description="风险等级"),
    judge_id: Optional[int] = Query(None, description="法官ID"),
    created_by: Optional[int] = Query(None, description="创建人ID"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    db: AsyncSession = Depends(get_db),
    service: CaseService = Depends(get_case_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_case_list(
        skip=skip,
        limit=page_size,
        status=status,
        case_type=case_type,
        risk_level=risk_level,
        judge_id=judge_id,
        created_by=created_by,
        keyword=keyword
    )
    
    response_items = [await enrich_case_response(item, db) for item in items]
    
    return CaseListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/{case_id}", response_model=CaseResponse)
async def get_case(
    case_id: int,
    db: AsyncSession = Depends(get_db),
    service: CaseService = Depends(get_case_service)
):
    case = await service.get_case_detail(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    return await enrich_case_response(case, db)


@router.post("/{case_id}/assign", response_model=CaseResponse)
async def assign_case(
    case_id: int,
    request: AssignmentRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CaseService = Depends(get_case_service)
):
    case = await service.get_case_detail(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    
    if case.need_leader_review and not case.leader_reviewed:
        raise HTTPException(status_code=400, detail="该案件需要院领导审核后才能分配")
    
    try:
        request.case_id = case_id
        request.case_type = case.case_type
        request.complexity = case.complexity
        request.priority = case.priority
        
        assignment_result = await service.assign_judge(request, assigned_by=current_user.id)
        updated_case = await service.assign_case_to_judge(
            case_id=case_id,
            judge_id=assignment_result.judge_id,
            assigned_by=current_user.id,
            assignment_result=assignment_result
        )
        
        await db.commit()
        await db.refresh(updated_case)
        return await enrich_case_response(updated_case, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"分配失败: {str(e)}")


@router.post("/{case_id}/status", response_model=CaseResponse)
async def change_case_status(
    case_id: int,
    request: StatusChangeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CaseService = Depends(get_case_service)
):
    case = await service.get_case_detail(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    
    try:
        updated_case = await service.change_case_status(
            case_id=case_id,
            new_status=request.new_status,
            changed_by=current_user.id,
            remarks=request.remarks
        )
        await db.commit()
        await db.refresh(updated_case)
        return await enrich_case_response(updated_case, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"状态变更失败: {str(e)}")


@router.post("/assess/complexity", response_model=ComplexityAssessmentResult)
async def assess_complexity(
    request: ComplexityAssessmentRequest,
    service: CaseService = Depends(get_case_service)
):
    return await service.assess_complexity(request)


@router.post("/assess/risk", response_model=RiskAssessmentResult)
async def assess_risk(
    request: RiskAssessmentRequest,
    service: CaseService = Depends(get_case_service)
):
    return await service.assess_risk(request)


@router.post("/assess/urgency", response_model=UrgencyAssessmentResult)
async def assess_urgency(
    request: UrgencyAssessmentRequest,
    service: CaseService = Depends(get_case_service)
):
    return await service.assess_urgency(request)


@router.post("/predict/duration", response_model=DurationPredictionResult)
async def predict_duration(
    request: DurationPredictionRequest,
    service: CaseService = Depends(get_case_service)
):
    return await service.predict_duration(request)


@router.post("/assign/preview", response_model=AssignmentResult)
async def preview_assignment(
    request: AssignmentRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CaseService = Depends(get_case_service)
):
    try:
        return await service.assign_judge(request, assigned_by=current_user.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"预分配失败: {str(e)}")


@router.get("/{case_id}/status-history", response_model=List[CaseStatusHistoryResponse])
async def get_case_status_history(
    case_id: int,
    db: AsyncSession = Depends(get_db),
    service: CaseService = Depends(get_case_service)
):
    from app.models.case import CaseStatusHistory
    from sqlalchemy import select
    
    case = await service.get_case_detail(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    
    stmt = (
        select(CaseStatusHistory)
        .where(CaseStatusHistory.case_id == case_id)
        .order_by(CaseStatusHistory.changed_at.desc())
    )
    result = await db.execute(stmt)
    histories = result.scalars().all()
    
    response_list = []
    for history in histories:
        resp = CaseStatusHistoryResponse.model_validate(history)
        if history.changed_by:
            user = await db.get(User, history.changed_by)
            if user:
                resp.changed_by_name = user.full_name
        response_list.append(resp)
    
    return response_list


@router.post("/{case_id}/leader-review", response_model=CaseResponse)
async def leader_review_case(
    case_id: int,
    approved: bool = Query(..., description="是否通过审核"),
    remarks: Optional[str] = Query(None, description="审核备注"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CaseService = Depends(get_case_service)
):
    from datetime import datetime
    
    case = await service.get_case_detail(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    
    if not case.need_leader_review:
        raise HTTPException(status_code=400, detail="该案件不需要院领导审核")
    
    try:
        case.leader_reviewed = True
        case.leader_reviewed_by = current_user.id
        case.leader_reviewed_at = datetime.utcnow()
        
        if not approved:
            case.status = CaseStatus.REJECTED
            await service.create_status_history(
                case_id=case_id,
                old_status=case.status,
                new_status=CaseStatus.REJECTED,
                changed_by=current_user.id,
                remarks=f"院领导审核不通过：{remarks or '未通过'}"
            )
        else:
            await service.create_status_history(
                case_id=case_id,
                old_status=case.status,
                new_status=case.status,
                changed_by=current_user.id,
                remarks=f"院领导审核通过：{remarks or '同意'}"
            )
        
        await db.commit()
        await db.refresh(case)
        return await enrich_case_response(case, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"审核失败: {str(e)}")
