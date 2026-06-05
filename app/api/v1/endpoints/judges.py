from typing import Optional, List
from fastapi import APIRouter, Depends, Query, status, HTTPException, Body
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, PermissionChecker
from app.models.user import User
from app.schemas.user import (
    JudgeCreate, JudgeUpdate, JudgeResponse, JudgeListResponse,
    JudgeLoadResponse
)
from app.services.user_service import UserService

router = APIRouter(prefix="/judges", tags=["法官管理"])


@router.get(
    "",
    response_model=JudgeListResponse,
    summary="获取法官列表",
    description="分页获取法官列表，支持关键词搜索、部门和专长过滤"
)
async def get_judges(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    department_id: Optional[int] = Query(None, description="部门ID"),
    specialty: Optional[str] = Query(None, description="专长领域"),
    is_active: Optional[bool] = Query(None, description="是否启用"),
    current_user: User = Depends(PermissionChecker(["judge:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    judges, total = await user_service.get_judge_list(
        page=page,
        page_size=page_size,
        keyword=keyword,
        department_id=department_id,
        specialty=specialty,
        is_active=is_active
    )

    judge_responses = [JudgeResponse.model_validate(judge) for judge in judges]

    return JudgeListResponse(
        total=total,
        items=judge_responses,
        page=page,
        page_size=page_size
    )


@router.get(
    "/{judge_id}",
    response_model=JudgeResponse,
    summary="获取法官详情",
    description="根据法官ID获取法官详细信息"
)
async def get_judge(
    judge_id: int,
    current_user: User = Depends(PermissionChecker(["judge:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    judge = await user_service.get_judge(judge_id)
    if not judge:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="法官不存在"
        )
    return JudgeResponse.model_validate(judge)


@router.post(
    "",
    response_model=JudgeResponse,
    summary="创建法官",
    description="创建新法官档案，关联现有用户"
)
async def create_judge(
    judge_data: JudgeCreate,
    current_user: User = Depends(PermissionChecker(["judge:create"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    judge = await user_service.create_judge(judge_data)
    return JudgeResponse.model_validate(judge)


@router.put(
    "/{judge_id}",
    response_model=JudgeResponse,
    summary="更新法官",
    description="更新法官信息"
)
async def update_judge(
    judge_id: int,
    judge_data: JudgeUpdate,
    current_user: User = Depends(PermissionChecker(["judge:edit"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    judge = await user_service.update_judge(judge_id, judge_data)
    return JudgeResponse.model_validate(judge)


@router.delete(
    "/{judge_id}",
    summary="删除法官",
    description="删除指定法官档案"
)
async def delete_judge(
    judge_id: int,
    current_user: User = Depends(PermissionChecker(["judge:delete"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    success = await user_service.delete_judge(judge_id)

    return {
        "message": "删除成功" if success else "删除失败",
        "code": status.HTTP_200_OK,
        "success": success
    }


@router.put(
    "/{judge_id}/specialties",
    response_model=JudgeResponse,
    summary="更新法官专长",
    description="更新法官的专长领域列表"
)
async def update_judge_specialties(
    judge_id: int,
    specialties: List[str] = Body(..., description="专长领域列表"),
    current_user: User = Depends(PermissionChecker(["judge:edit"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    judge = await user_service.update_judge_specialties(judge_id, specialties)
    return JudgeResponse.model_validate(judge)


@router.get(
    "/{judge_id}/load",
    response_model=JudgeLoadResponse,
    summary="查询法官负荷",
    description="获取指定法官的当前工作负荷信息"
)
async def get_judge_load(
    judge_id: int,
    current_user: User = Depends(PermissionChecker(["judge:view", "judge:load"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    return await user_service.get_judge_load(judge_id)


@router.get(
    "/load/all",
    response_model=List[JudgeLoadResponse],
    summary="查询所有法官负荷",
    description="获取所有法官的工作负荷信息，支持部门过滤"
)
async def get_all_judges_load(
    department_id: Optional[int] = Query(None, description="部门ID"),
    min_load_ratio: Optional[float] = Query(None, ge=0, le=1, description="最低负荷率"),
    current_user: User = Depends(PermissionChecker(["judge:view", "judge:load"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    return await user_service.get_all_judges_load(
        department_id=department_id,
        min_load_ratio=min_load_ratio
    )


@router.get(
    "/user/{user_id}",
    response_model=JudgeResponse,
    summary="根据用户ID查询法官",
    description="通过关联的用户ID获取法官信息"
)
async def get_judge_by_user_id(
    user_id: int,
    current_user: User = Depends(PermissionChecker(["judge:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    judge = await user_service.get_judge_by_user_id(user_id)
    if not judge:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="该用户不是法官或不存在"
        )
    return JudgeResponse.model_validate(judge)
