from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.execution import ExecutionStatus, PropertyType
from app.models.user import User, Judge
from app.models.case import Case
from app.schemas.execution import (
    ExecutionTaskCreate, ExecutionTaskUpdate, ExecutionTaskResponse, ExecutionTaskListResponse,
    PropertyClueCreate, PropertyClueUpdate, PropertyClueVerifyRequest, PropertyClueResponse,
    ExecutionActionCreate, ExecutionActionUpdate, ExecutionActionResponse,
    ExecutionTaskAssignRequest, ExecutionTaskAssignResult,
    PropertyDisposalRequest, ExecutionProgressUpdate,
    SuperviseRequest, SuperviseResponse, ExecutionStatisticsResponse,
    ExecutionStatusHistoryResponse
)
from app.services.execution_service import ExecutionService

router = APIRouter(prefix="/executions", tags=["executions"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


async def get_execution_service(db: AsyncSession = Depends(get_db)) -> ExecutionService:
    return ExecutionService(db)


async def enrich_execution_response(task, db: AsyncSession):
    from app.models.case import Case

    response = ExecutionTaskResponse.model_validate(task)

    if task.judge_id:
        judge = await db.get(Judge, task.judge_id)
        if judge:
            user = await db.get(User, judge.user_id)
            if user:
                response.judge_name = user.full_name

    if task.case_id:
        case = await db.get(Case, task.case_id)
        if case:
            response.case_number = case.case_number
            response.case_title = case.title

    if task.escalated_to:
        director = await db.get(User, task.escalated_to)
        if director:
            response.escalated_to_name = director.full_name

    return response


async def enrich_property_clue_response(clue, db: AsyncSession):
    response = PropertyClueResponse.model_validate(clue)

    if clue.verified_by:
        user = await db.get(User, clue.verified_by)
        if user:
            pass

    if clue.created_by:
        user = await db.get(User, clue.created_by)
        if user:
            pass

    return response


async def enrich_execution_action_response(action, db: AsyncSession):
    response = ExecutionActionResponse.model_validate(action)

    if action.executed_by:
        user = await db.get(User, action.executed_by)
        if user:
            response.executed_by_name = user.full_name

    return response


@router.post("/tasks", response_model=ExecutionTaskResponse, status_code=201)
async def create_execution_task(
    request: ExecutionTaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        task = await service.create_execution_task(request, created_by=current_user.id)
        await db.commit()
        await db.refresh(task)
        return await enrich_execution_response(task, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建执行任务失败: {str(e)}")


@router.get("/tasks", response_model=ExecutionTaskListResponse)
async def get_execution_tasks(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    status: Optional[ExecutionStatus] = Query(None, description="执行状态"),
    judge_id: Optional[int] = Query(None, description="法官ID"),
    case_id: Optional[int] = Query(None, description="案件ID"),
    is_overdue: Optional[bool] = Query(None, description="是否超期"),
    is_escalated: Optional[bool] = Query(None, description="是否督办"),
    region: Optional[str] = Query(None, description="执行区域"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_execution_task_list(
        skip=skip,
        limit=page_size,
        status=status,
        judge_id=judge_id,
        case_id=case_id,
        is_overdue=is_overdue,
        is_escalated=is_escalated,
        region=region,
        keyword=keyword
    )

    response_items = [await enrich_execution_response(item, db) for item in items]

    return ExecutionTaskListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/tasks/{task_id}", response_model=ExecutionTaskResponse)
async def get_execution_task(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    task = await service.get_execution_task_detail(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="执行任务不存在")
    return await enrich_execution_response(task, db)


@router.put("/tasks/{task_id}", response_model=ExecutionTaskResponse)
async def update_execution_task(
    task_id: int,
    request: ExecutionTaskUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    task = await service.get_execution_task_detail(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="执行任务不存在")

    try:
        updated_task = await service.update_execution_task(
            task_id=task_id,
            request=request,
            updated_by=current_user.id
        )
        await db.commit()
        await db.refresh(updated_task)
        return await enrich_execution_response(updated_task, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新执行任务失败: {str(e)}")


@router.post("/tasks/assign", response_model=ExecutionTaskResponse)
async def assign_execution_task(
    request: ExecutionTaskAssignRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    task = await service.get_execution_task_detail(request.execution_task_id)
    if not task:
        raise HTTPException(status_code=404, detail="执行任务不存在")

    try:
        assignment_result = await service.assign_execution_judge(
            request=request,
            assigned_by=current_user.id
        )
        updated_task = await service.assign_task_to_judge(
            task_id=request.execution_task_id,
            judge_id=assignment_result.judge_id,
            assigned_by=current_user.id,
            assignment_result=assignment_result
        )

        await db.commit()
        await db.refresh(updated_task)
        return await enrich_execution_response(updated_task, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"分配执行任务失败: {str(e)}")


@router.post("/tasks/assign/preview", response_model=ExecutionTaskAssignResult)
async def preview_assignment(
    request: ExecutionTaskAssignRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        return await service.assign_execution_judge(
            request=request,
            assigned_by=current_user.id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"预分配失败: {str(e)}")


@router.post("/tasks/{task_id}/progress", response_model=ExecutionTaskResponse)
async def update_execution_progress(
    task_id: int,
    request: ExecutionProgressUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    task = await service.get_execution_task_detail(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="执行任务不存在")

    try:
        updated_task = await service.update_execution_progress(
            task_id=task_id,
            request=request,
            updated_by=current_user.id
        )
        await db.commit()
        await db.refresh(updated_task)
        return await enrich_execution_response(updated_task, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新执行进度失败: {str(e)}")


@router.post("/tasks/{task_id}/supervise", response_model=SuperviseResponse)
async def supervise_execution_task(
    task_id: int,
    request: SuperviseRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    task = await service.get_execution_task_detail(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="执行任务不存在")

    try:
        request.execution_task_id = task_id
        result = await service.supervise_task(
            request=request,
            supervised_by=current_user.id
        )
        await db.commit()
        return result
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"督办失败: {str(e)}")


@router.get("/tasks/{task_id}/status-history", response_model=List[ExecutionStatusHistoryResponse])
async def get_execution_status_history(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    task = await service.get_execution_task_detail(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="执行任务不存在")

    histories = await service.get_status_history(task_id)

    response_list = []
    for history in histories:
        resp = ExecutionStatusHistoryResponse.model_validate(history)
        if history.changed_by:
            user = await db.get(User, history.changed_by)
            if user:
                resp.changed_by_name = user.full_name
        response_list.append(resp)

    return response_list


@router.post("/property-clues", response_model=PropertyClueResponse, status_code=201)
async def create_property_clue(
    request: PropertyClueCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        clue = await service.create_property_clue(request, created_by=current_user.id)
        await db.commit()
        await db.refresh(clue)
        return await enrich_property_clue_response(clue, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建财产线索失败: {str(e)}")


@router.get("/property-clues", response_model=List[PropertyClueResponse])
async def get_property_clues(
    execution_task_id: Optional[int] = Query(None, description="执行任务ID"),
    property_type: Optional[PropertyType] = Query(None, description="财产类型"),
    verification_status: Optional[str] = Query(None, description="验证状态"),
    is_valid: Optional[bool] = Query(None, description="是否有效"),
    region: Optional[str] = Query(None, description="财产所在地"),
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    clues = await service.get_property_clues(
        execution_task_id=execution_task_id,
        property_type=property_type,
        verification_status=verification_status,
        is_valid=is_valid,
        region=region
    )

    return [await enrich_property_clue_response(clue, db) for clue in clues]


@router.put("/property-clues/{clue_id}", response_model=PropertyClueResponse)
async def update_property_clue(
    clue_id: int,
    request: PropertyClueUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        updated_clue = await service.update_property_clue(
            clue_id=clue_id,
            request=request,
            updated_by=current_user.id
        )
        if not updated_clue:
            raise HTTPException(status_code=404, detail="财产线索不存在")

        await db.commit()
        await db.refresh(updated_clue)
        return await enrich_property_clue_response(updated_clue, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新财产线索失败: {str(e)}")


@router.post("/property-clues/{clue_id}/verify", response_model=PropertyClueResponse)
async def verify_property_clue(
    clue_id: int,
    request: PropertyClueVerifyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        verified_clue = await service.verify_property_clue(
            clue_id=clue_id,
            request=request,
            verified_by=current_user.id
        )
        if not verified_clue:
            raise HTTPException(status_code=404, detail="财产线索不存在")

        await db.commit()
        await db.refresh(verified_clue)
        return await enrich_property_clue_response(verified_clue, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"验证财产线索失败: {str(e)}")


@router.post("/property-disposal", response_model=ExecutionActionResponse, status_code=201)
async def dispose_property(
    request: PropertyDisposalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        action = await service.dispose_property(
            request=request,
            executed_by=current_user.id
        )
        await db.commit()
        await db.refresh(action)
        return await enrich_execution_action_response(action, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"财产处置失败: {str(e)}")


@router.post("/actions", response_model=ExecutionActionResponse, status_code=201)
async def create_execution_action(
    request: ExecutionActionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        action = await service.create_execution_action(
            request=request,
            executed_by=current_user.id
        )
        await db.commit()
        await db.refresh(action)
        return await enrich_execution_action_response(action, db)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建执行动作失败: {str(e)}")


@router.get("/actions", response_model=List[ExecutionActionResponse])
async def get_execution_actions(
    execution_task_id: Optional[int] = Query(None, description="执行任务ID"),
    property_clue_id: Optional[int] = Query(None, description="财产线索ID"),
    action_type: Optional[str] = Query(None, description="动作类型"),
    status: Optional[str] = Query(None, description="状态"),
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    actions = await service.get_execution_actions(
        execution_task_id=execution_task_id,
        property_clue_id=property_clue_id,
        action_type=action_type,
        status=status
    )

    return [await enrich_execution_action_response(action, db) for action in actions]


@router.put("/actions/{action_id}", response_model=ExecutionActionResponse)
async def update_execution_action(
    action_id: int,
    request: ExecutionActionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        updated_action = await service.update_execution_action(
            action_id=action_id,
            request=request,
            updated_by=current_user.id
        )
        if not updated_action:
            raise HTTPException(status_code=404, detail="执行动作不存在")

        await db.commit()
        await db.refresh(updated_action)
        return await enrich_execution_action_response(updated_action, db)
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新执行动作失败: {str(e)}")


@router.get("/statistics", response_model=ExecutionStatisticsResponse)
async def get_execution_statistics(
    service: ExecutionService = Depends(get_execution_service)
):
    return await service.get_statistics()


@router.post("/check-overdue")
async def check_overdue_tasks(
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        overdue_tasks = await service.check_overdue_tasks()
        return {
            "overdue_tasks_count": len(overdue_tasks),
            "task_ids": [task.id for task in overdue_tasks]
        }
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"检查超期任务失败: {str(e)}")


@router.post("/escalate-overdue")
async def escalate_overdue_tasks(
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        escalated_tasks = await service.escalate_overdue_tasks()
        return {
            "escalated_tasks_count": len(escalated_tasks),
            "task_ids": [task.id for task in escalated_tasks]
        }
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"升级督办任务失败: {str(e)}")


@router.post("/auto-generate")
async def auto_generate_tasks(
    db: AsyncSession = Depends(get_db),
    service: ExecutionService = Depends(get_execution_service)
):
    try:
        created_tasks = await service.auto_generate_execution_tasks()
        return {
            "created_tasks_count": len(created_tasks),
            "task_ids": [task.id for task in created_tasks]
        }
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"自动生成执行任务失败: {str(e)}")
