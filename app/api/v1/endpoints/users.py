from typing import Optional, List
from fastapi import APIRouter, Depends, Query, status, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, PermissionChecker
from app.models.user import User
from app.schemas.user import (
    UserCreate, UserUpdate, UserResponse, UserListResponse
)
from app.services.user_service import UserService
from app.services.auth_service import AuthService

router = APIRouter(prefix="/users", tags=["用户管理"])


@router.get(
    "",
    response_model=UserListResponse,
    summary="获取用户列表",
    description="分页获取用户列表，支持关键词搜索和状态过滤"
)
async def get_users(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    is_active: Optional[bool] = Query(None, description="是否启用"),
    role_id: Optional[int] = Query(None, description="角色ID"),
    current_user: User = Depends(PermissionChecker(["user:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    users, total = await user_service.get_user_list(
        page=page,
        page_size=page_size,
        keyword=keyword,
        is_active=is_active,
        role_id=role_id
    )

    user_responses = [UserResponse.model_validate(user) for user in users]

    return UserListResponse(
        total=total,
        items=user_responses,
        page=page,
        page_size=page_size
    )


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    summary="获取用户详情",
    description="根据用户ID获取用户详细信息"
)
async def get_user(
    user_id: int,
    current_user: User = Depends(PermissionChecker(["user:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    user = await user_service.get_user(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="用户不存在"
        )
    return UserResponse.model_validate(user)


@router.post(
    "",
    response_model=UserResponse,
    summary="创建用户",
    description="创建新用户，支持分配角色"
)
async def create_user(
    user_data: UserCreate,
    current_user: User = Depends(PermissionChecker(["user:create"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    user = await user_service.create_user(user_data, created_by=current_user.id)
    return UserResponse.model_validate(user)


@router.put(
    "/{user_id}",
    response_model=UserResponse,
    summary="更新用户",
    description="更新用户信息，支持修改角色"
)
async def update_user(
    user_id: int,
    user_data: UserUpdate,
    current_user: User = Depends(PermissionChecker(["user:edit"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    user = await user_service.update_user(user_id, user_data, updated_by=current_user.id)
    return UserResponse.model_validate(user)


@router.delete(
    "/{user_id}",
    summary="删除用户",
    description="删除指定用户"
)
async def delete_user(
    user_id: int,
    current_user: User = Depends(PermissionChecker(["user:delete"])),
    db: AsyncSession = Depends(get_db)
):
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能删除自己"
        )

    user_service = UserService(db)
    success = await user_service.delete_user(user_id)

    return {
        "message": "删除成功" if success else "删除失败",
        "code": status.HTTP_200_OK,
        "success": success
    }


@router.post(
    "/{user_id}/roles",
    response_model=UserResponse,
    summary="分配用户角色",
    description="为用户分配角色，覆盖原有角色"
)
async def assign_user_roles(
    user_id: int,
    role_ids: List[int],
    current_user: User = Depends(PermissionChecker(["user:edit", "role:assign"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    user = await user_service.assign_roles(user_id, role_ids, assigned_by=current_user.id)
    return UserResponse.model_validate(user)


@router.post(
    "/{user_id}/reset-password",
    summary="重置用户密码",
    description="管理员重置用户密码"
)
async def reset_user_password(
    user_id: int,
    new_password: str = Query(..., min_length=6, description="新密码"),
    current_user: User = Depends(PermissionChecker(["user:edit"])),
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    success = await auth_service.reset_password(user_id, new_password)

    return {
        "message": "密码重置成功" if success else "密码重置失败",
        "code": status.HTTP_200_OK,
        "success": success
    }


@router.patch(
    "/{user_id}/toggle-active",
    response_model=UserResponse,
    summary="启用/禁用用户",
    description="切换用户的启用状态"
)
async def toggle_user_active(
    user_id: int,
    current_user: User = Depends(PermissionChecker(["user:edit"])),
    db: AsyncSession = Depends(get_db)
):
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能禁用自己"
        )

    user_service = UserService(db)
    user = await user_service.get_user(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="用户不存在"
        )

    from app.schemas.user import UserUpdate
    update_data = UserUpdate(is_active=not user.is_active)
    user = await user_service.update_user(user_id, update_data, updated_by=current_user.id)

    return UserResponse.model_validate(user)
