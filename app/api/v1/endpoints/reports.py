from typing import Any, Dict, List, Optional
from datetime import datetime, date
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.report import ReportType
from app.models.user import User, Judge, Department
from app.schemas.report import (
    QualityReportResponse, QualityReportListResponse,
    ReportExportRequest, ReportExportResponse,
    ReportGenerateRequest, ReportGenerateResult,
    KPICreate, KPIUpdate, KPIResponse, KPIListResponse,
    KPIDataResponse, KPIDataListResponse, KPIDataQuery,
    KPITrendResponse, QualityReportCreate
)
from app.services.report_service import ReportService
from app.tasks.report_tasks import generate_custom_report, generate_excel_export


router = APIRouter(prefix="/reports", tags=["reports"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


async def get_report_service(db: AsyncSession = Depends(get_db)) -> ReportService:
    return ReportService(db)


async def enrich_report_response(report, db: AsyncSession):
    response = QualityReportResponse.model_validate(report)

    if report.generated_by:
        creator = await db.get(User, report.generated_by)
        if creator:
            response.generated_by_name = creator.full_name

    return response


async def enrich_kpi_data_response(kpi_data, db: AsyncSession):
    response = KPIDataResponse.model_validate(kpi_data)

    from app.models.report import KPI
    kpi = await db.get(KPI, kpi_data.kpi_id)
    if kpi:
        response.kpi_name = kpi.name
        response.kpi_code = kpi.kpi_code

    if kpi_data.judge_id:
        judge = await db.get(Judge, kpi_data.judge_id)
        if judge:
            user = await db.get(User, judge.user_id)
            if user:
                response.judge_name = user.full_name

    if kpi_data.department_id:
        dept = await db.get(Department, kpi_data.department_id)
        if dept:
            response.department_name = dept.name

    return response


async def enrich_export_response(export, db: AsyncSession):
    response = ReportExportResponse.model_validate(export)

    user = await db.get(User, export.user_id)
    if user:
        response.user_name = user.full_name

    if export.file_path:
        response.download_url = f"/download/{export.id}"

    return response


@router.get("", response_model=QualityReportListResponse)
async def get_reports(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    report_type: Optional[str] = Query(None, description="报告类型"),
    start_date: Optional[datetime] = Query(None, description="开始日期"),
    end_date: Optional[datetime] = Query(None, description="结束日期"),
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_report_list(
        skip=skip,
        limit=page_size,
        report_type=report_type,
        start_date=start_date,
        end_date=end_date
    )

    response_items = [await enrich_report_response(item, db) for item in items]

    return QualityReportListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/{report_id}", response_model=QualityReportResponse)
async def get_report(
    report_id: int,
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    report = await service.get_report_detail(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    return await enrich_report_response(report, db)


@router.post("/generate", response_model=ReportGenerateResult)
async def generate_report(
    request: ReportGenerateRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ReportService = Depends(get_report_service)
):
    try:
        period_start = request.period_start
        period_end = request.period_end

        if not period_start or not period_end:
            base_date = datetime.utcnow()
            period_start, period_end = service._get_period_range(request.report_type, base_date)

        report = await service.generate_quality_report(
            report_type=request.report_type,
            report_date=datetime.utcnow(),
            period_start=period_start,
            period_end=period_end,
            generated_by=current_user.id
        )
        await db.commit()
        await db.refresh(report)

        return ReportGenerateResult(
            report_id=report.id,
            report_type=report.report_type,
            report_date=report.report_date,
            status="completed",
            message=f"{request.report_type.value}报告生成成功"
        )
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"生成报告失败: {str(e)}")


@router.post("/generate/async", response_model=ReportGenerateResult)
async def generate_report_async(
    request: ReportGenerateRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ReportService = Depends(get_report_service)
):
    base_date = datetime.utcnow()
    period_start, period_end = service._get_period_range(request.report_type, base_date)

    background_tasks.add_task(
        generate_custom_report.delay,
        report_type=request.report_type.value,
        period_start_str=period_start.isoformat(),
        period_end_str=period_end.isoformat(),
        generated_by=current_user.id
    )

    return ReportGenerateResult(
        report_id=0,
        report_type=request.report_type.value,
        report_date=base_date,
        status="processing",
        message="报告生成任务已提交，正在后台处理中"
    )


@router.post("/export", response_model=ReportExportResponse)
async def create_export(
    request: ReportExportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ReportService = Depends(get_report_service)
):
    try:
        export = await service.create_export_request(
            request=request,
            user_id=current_user.id
        )
        await db.commit()
        await db.refresh(export)

        generate_excel_export.delay(export.id)

        return await enrich_export_response(export, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建导出任务失败: {str(e)}")


@router.get("/exports", response_model=List[ReportExportResponse])
async def get_exports(
    status: Optional[str] = Query(None, description="导出状态"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ReportService = Depends(get_report_service)
):
    total, items = await service.get_export_list(
        user_id=current_user.id,
        status=status,
        skip=skip,
        limit=limit
    )

    return [await enrich_export_response(item, db) for item in items]


@router.get("/exports/{export_id}", response_model=ReportExportResponse)
async def get_export(
    export_id: int,
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    export = await service.get_export_detail(export_id)
    if not export:
        raise HTTPException(status_code=404, detail="导出记录不存在")
    return await enrich_export_response(export, db)


@router.get("/kpi/list", response_model=KPIListResponse)
async def get_kpi_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
    is_active: Optional[bool] = Query(None, description="是否启用"),
    service: ReportService = Depends(get_report_service)
):
    total, items = await service.get_kpi_list(
        skip=skip,
        limit=limit,
        is_active=is_active
    )

    return KPIListResponse(
        total=total,
        items=[KPIResponse.model_validate(item) for item in items]
    )


@router.post("/kpi/init", response_model=Dict[str, int])
async def init_default_kpis(
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    try:
        created_count = await service.initialize_default_kpis()
        await db.commit()
        return {"created_count": created_count}
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"初始化KPI失败: {str(e)}")


@router.post("/kpi", response_model=KPIResponse)
async def create_kpi(
    request: KPICreate,
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    try:
        kpi = await service.create_kpi(request)
        await db.commit()
        await db.refresh(kpi)
        return KPIResponse.model_validate(kpi)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建KPI失败: {str(e)}")


@router.put("/kpi/{kpi_id}", response_model=KPIResponse)
async def update_kpi(
    kpi_id: int,
    request: KPIUpdate,
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    try:
        kpi = await service.update_kpi(kpi_id, request)
        if not kpi:
            raise HTTPException(status_code=404, detail="KPI不存在")
        await db.commit()
        await db.refresh(kpi)
        return KPIResponse.model_validate(kpi)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新KPI失败: {str(e)}")


@router.get("/kpi/data", response_model=KPIDataListResponse)
async def get_kpi_data(
    kpi_id: Optional[int] = Query(None, description="KPI ID"),
    kpi_code: Optional[str] = Query(None, description="KPI编码"),
    period_type: Optional[str] = Query(None, description="周期类型"),
    start_date: Optional[datetime] = Query(None, description="开始日期"),
    end_date: Optional[datetime] = Query(None, description="结束日期"),
    judge_id: Optional[int] = Query(None, description="法官ID"),
    department_id: Optional[int] = Query(None, description="庭室ID"),
    case_type: Optional[str] = Query(None, description="案件类型"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    service: ReportService = Depends(get_report_service)
):
    total, items = await service.get_kpi_data(
        kpi_id=kpi_id,
        kpi_code=kpi_code,
        period_type=period_type,
        start_date=start_date,
        end_date=end_date,
        judge_id=judge_id,
        department_id=department_id,
        case_type=case_type,
        skip=skip,
        limit=limit
    )

    response_items = [await enrich_kpi_data_response(item, db) for item in items]

    return KPIDataListResponse(
        total=total,
        items=response_items
    )


@router.get("/kpi/trend/{kpi_code}", response_model=KPITrendResponse)
async def get_kpi_trend(
    kpi_code: str,
    period_type: str = Query("monthly", description="周期类型"),
    start_date: Optional[datetime] = Query(None, description="开始日期"),
    end_date: Optional[datetime] = Query(None, description="结束日期"),
    judge_id: Optional[int] = Query(None, description="法官ID"),
    department_id: Optional[int] = Query(None, description="庭室ID"),
    service: ReportService = Depends(get_report_service)
):
    try:
        trend_data = await service.get_kpi_trend(
            kpi_code=kpi_code,
            period_type=period_type,
            start_date=start_date,
            end_date=end_date,
            judge_id=judge_id,
            department_id=department_id
        )
        return KPITrendResponse(**trend_data)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取KPI趋势失败: {str(e)}")


@router.post("/kpi/update-data", response_model=Dict[str, Any])
async def update_kpi_data_now(
    period_type: str = Query("daily", description="周期类型"),
    current_user: User = Depends(get_current_user)
):
    from app.tasks.report_tasks import update_kpi_data as update_kpi_data_task
    task = update_kpi_data_task.delay(period_type=period_type)

    return {
        "task_id": task.id,
        "status": "processing",
        "message": f"KPI数据更新任务已提交，周期类型: {period_type}"
    }
