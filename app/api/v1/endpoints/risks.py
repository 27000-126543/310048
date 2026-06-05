from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.user import User, Judge
from app.schemas.risk import (
    AlertType, AlertLevel, AlertStatus,
    RiskAlertResponse, RiskAlertListResponse,
    RiskAlertCreate, AlertProcessRequest,
    CaseBacklogInfo, AppealReversalTrend,
    RiskScoreDetail, WeightAdjustmentSuggestion,
    JudgePerformanceStats, BacklogCalculationRequest,
    WeightAdjustmentRequest, PerformanceStatsRequest
)
from app.services.risk_service import RiskService

router = APIRouter(prefix="/risks", tags=["risks"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


async def get_risk_service(db: AsyncSession = Depends(get_db)) -> RiskService:
    return RiskService(db)


async def enrich_alert_response(alert, db: AsyncSession):
    response = RiskAlertResponse.model_validate(alert)

    if alert.resolved_by:
        user = await db.get(User, alert.resolved_by)
        if user:
            response.resolved_by_name = user.full_name

    return response


@router.get("/alerts", response_model=RiskAlertListResponse)
async def get_alert_list(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    alert_type: Optional[AlertType] = Query(None, description="预警类型"),
    alert_level: Optional[AlertLevel] = Query(None, description="预警级别"),
    is_resolved: Optional[bool] = Query(None, description="是否已处理"),
    judge_id: Optional[int] = Query(None, description="法官ID"),
    department_id: Optional[int] = Query(None, description="部门ID"),
    db: AsyncSession = Depends(get_db),
    service: RiskService = Depends(get_risk_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_alert_list(
        skip=skip,
        limit=page_size,
        alert_type=alert_type,
        alert_level=alert_level,
        is_resolved=is_resolved,
        judge_id=judge_id,
        department_id=department_id
    )

    response_items = [await enrich_alert_response(item, db) for item in items]

    return RiskAlertListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/alerts/{alert_id}", response_model=RiskAlertResponse)
async def get_alert_detail(
    alert_id: int,
    db: AsyncSession = Depends(get_db),
    service: RiskService = Depends(get_risk_service)
):
    alert = await service.get_alert_detail(alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="预警不存在")
    return await enrich_alert_response(alert, db)


@router.post("/alerts/{alert_id}/process", response_model=RiskAlertResponse)
async def process_alert(
    alert_id: int,
    request: AlertProcessRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: RiskService = Depends(get_risk_service)
):
    alert = await service.get_alert_detail(alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="预警不存在")

    try:
        updated_alert = await service.process_alert(
            alert_id=alert_id,
            status=request.status,
            processed_by=current_user.id,
            resolution_notes=request.resolution_notes
        )
        await db.commit()
        await db.refresh(updated_alert)
        return await enrich_alert_response(updated_alert, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"处理预警失败: {str(e)}")


@router.post("/alerts", response_model=RiskAlertResponse, status_code=201)
async def create_alert(
    request: RiskAlertCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: RiskService = Depends(get_risk_service)
):
    try:
        alert = await service.create_alert(request, created_by=current_user.id)
        await db.commit()
        await db.refresh(alert)
        return await enrich_alert_response(alert, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建预警失败: {str(e)}")


@router.get("/backlog", response_model=List[CaseBacklogInfo])
async def get_backlog_info(
    department_id: Optional[int] = Query(None, description="部门ID"),
    threshold_ratio: float = Query(1.5, ge=1.0, le=3.0, description="积压率阈值倍数"),
    service: RiskService = Depends(get_risk_service)
):
    return await service.get_all_backlog_info(
        department_id=department_id,
        threshold_ratio=threshold_ratio
    )


@router.get("/backlog/{judge_id}", response_model=CaseBacklogInfo)
async def get_judge_backlog(
    judge_id: int,
    threshold_ratio: float = Query(1.5, ge=1.0, le=3.0, description="积压率阈值倍数"),
    service: RiskService = Depends(get_risk_service)
):
    info = await service.get_judge_backlog_info(judge_id, threshold_ratio)
    if not info:
        raise HTTPException(status_code=404, detail="法官不存在或未激活")
    return info


@router.post("/backlog/calculate", response_model=List[CaseBacklogInfo])
async def calculate_backlog(
    request: BacklogCalculationRequest,
    service: RiskService = Depends(get_risk_service)
):
    return await service.get_all_backlog_info(
        department_id=request.department_id,
        threshold_ratio=request.threshold_ratio
    )


@router.get("/appeal-trend/{judge_id}", response_model=AppealReversalTrend)
async def get_appeal_reversal_trend(
    judge_id: int,
    months: int = Query(6, ge=3, le=12, description="统计月数"),
    service: RiskService = Depends(get_risk_service)
):
    trend = await service.get_appeal_reversal_trend(judge_id, months)
    if not trend:
        raise HTTPException(status_code=404, detail="法官不存在或未激活")
    return trend


@router.get("/risk-score/{judge_id}", response_model=RiskScoreDetail)
async def calculate_risk_score(
    judge_id: int,
    service: RiskService = Depends(get_risk_service)
):
    score = await service.calculate_risk_score(judge_id)
    if not score:
        raise HTTPException(status_code=404, detail="法官不存在或未激活")
    return score


@router.get("/weight-suggestion/{judge_id}", response_model=WeightAdjustmentSuggestion)
async def get_weight_adjustment_suggestion(
    judge_id: int,
    service: RiskService = Depends(get_risk_service)
):
    suggestion = await service.suggest_weight_adjustment(judge_id, auto_apply=False)
    if not suggestion:
        raise HTTPException(status_code=404, detail="法官不存在或未激活")
    return suggestion


@router.post("/weight-adjustment", response_model=WeightAdjustmentSuggestion)
async def apply_weight_adjustment(
    request: WeightAdjustmentRequest,
    db: AsyncSession = Depends(get_db),
    service: RiskService = Depends(get_risk_service)
):
    suggestion = await service.suggest_weight_adjustment(
        judge_id=request.judge_id,
        auto_apply=request.auto_apply
    )
    if not suggestion:
        raise HTTPException(status_code=404, detail="法官不存在或未激活")

    if request.auto_apply:
        await db.commit()

    return suggestion


@router.get("/performance", response_model=List[JudgePerformanceStats])
async def get_performance_stats(
    judge_id: Optional[int] = Query(None, description="法官ID"),
    department_id: Optional[int] = Query(None, description="部门ID"),
    period_type: str = Query("monthly", description="统计周期：weekly/monthly/quarterly/yearly"),
    service: RiskService = Depends(get_risk_service)
):
    return await service.get_performance_stats(
        judge_id=judge_id,
        department_id=department_id,
        period_type=period_type
    )


@router.post("/performance/query", response_model=List[JudgePerformanceStats])
async def query_performance_stats(
    request: PerformanceStatsRequest,
    service: RiskService = Depends(get_risk_service)
):
    return await service.get_performance_stats(
        judge_id=request.judge_id,
        department_id=request.department_id,
        period_type=request.period_type,
        start_date=request.start_date,
        end_date=request.end_date
    )


@router.post("/performance/update/{judge_id}", response_model=JudgePerformanceStats)
async def update_judge_performance(
    judge_id: int,
    period_type: str = Query("monthly", description="统计周期"),
    db: AsyncSession = Depends(get_db),
    service: RiskService = Depends(get_risk_service)
):
    try:
        performance = await service.update_judge_performance(judge_id, period_type)
        if not performance:
            raise HTTPException(status_code=404, detail="法官不存在或未激活")

        await db.commit()

        stats_list = await service.get_performance_stats(
            judge_id=judge_id,
            period_type=period_type
        )

        if stats_list:
            return stats_list[0]
        else:
            raise HTTPException(status_code=404, detail="绩效统计数据不存在")
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新绩效失败: {str(e)}")


@router.post("/monitor/workload", response_model=dict)
async def trigger_workload_monitoring(
    db: AsyncSession = Depends(get_db),
    service: RiskService = Depends(get_risk_service)
):
    try:
        result = await service.monitor_judge_workload()
        await db.commit()
        return result
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"监控法官工作量失败: {str(e)}")


@router.post("/monitor/generate-alerts", response_model=dict)
async def trigger_generate_alerts(
    db: AsyncSession = Depends(get_db),
    service: RiskService = Depends(get_risk_service)
):
    try:
        result = await service.generate_risk_alerts()
        await db.commit()
        return result
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"生成风险预警失败: {str(e)}")


@router.get("/stats/summary", response_model=dict)
async def get_risk_summary(
    service: RiskService = Depends(get_risk_service),
    db: AsyncSession = Depends(get_db)
):
    from sqlalchemy import select, func, and_
    from app.models.case import RiskAlert
    from app.models.user import Judge

    pending_alerts_stmt = (
        select(func.count(RiskAlert.id))
        .where(RiskAlert.is_resolved == False)
    )
    pending_result = await db.execute(pending_alerts_stmt)
    pending_alerts = pending_result.scalar() or 0

    high_alerts_stmt = (
        select(func.count(RiskAlert.id))
        .where(
            and_(
                RiskAlert.is_resolved == False,
                RiskAlert.alert_level.in_(["high", "critical"])
            )
        )
    )
    high_result = await db.execute(high_alerts_stmt)
    high_alerts = high_result.scalar() or 0

    judges_stmt = select(func.count(Judge.id)).where(Judge.is_active == True)
    judges_result = await db.execute(judges_stmt)
    active_judges = judges_result.scalar() or 0

    backlog_info = await service.get_all_backlog_info()
    over_threshold = sum(1 for info in backlog_info if info.is_over_threshold)

    return {
        "pending_alerts": pending_alerts,
        "high_priority_alerts": high_alerts,
        "active_judges": active_judges,
        "judges_over_backlog_threshold": over_threshold,
        "backlog_threshold_percentage": round(over_threshold / max(active_judges, 1) * 100, 2)
    }
