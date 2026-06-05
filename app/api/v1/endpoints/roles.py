from typing import Optional, List
from fastapi import APIRouter, Depends, Query, status, HTTPException, Body
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, PermissionChecker
from app.models.user import User
from app.schemas.user import (
    RoleCreate, RoleUpdate, RoleResponse, RoleListResponse,
    DepartmentCreate, DepartmentUpdate, DepartmentResponse
)
from app.services.user_service import UserService

router = APIRouter(tags=["角色与权限"])


role_router = APIRouter(prefix="/roles", tags=["角色管理"])
dept_router = APIRouter(prefix="/departments", tags=["部门管理"])


@role_router.get(
    "",
    response_model=RoleListResponse,
    summary="获取角色列表",
    description="获取所有角色列表"
)
async def get_roles(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(100, ge=1, le=100, description="每页数量"),
    is_active: Optional[bool] = Query(None, description="是否启用"),
    current_user: User = Depends(PermissionChecker(["role:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    roles, total = await user_service.get_role_list(
        page=page,
        page_size=page_size,
        is_active=is_active
    )

    role_responses = []
    for role in roles:
        permissions = await user_service.get_role_permissions(role.id)
        role_dict = role.__dict__.copy()
        role_dict["permissions"] = permissions
        role_responses.append(RoleResponse.model_validate(role_dict))

    return RoleListResponse(
        total=total,
        items=role_responses,
        page=page,
        page_size=page_size
    )


@role_router.get(
    "/all",
    response_model=List[RoleResponse],
    summary="获取所有角色(不分页)",
    description="获取所有启用的角色列表，用于下拉选择"
)
async def get_all_roles(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    roles, _ = await user_service.get_role_list(
        page=1,
        page_size=100,
        is_active=True
    )

    role_responses = []
    for role in roles:
        permissions = await user_service.get_role_permissions(role.id)
        role_dict = role.__dict__.copy()
        role_dict["permissions"] = permissions
        role_responses.append(RoleResponse.model_validate(role_dict))

    return role_responses


@role_router.get(
    "/{role_id}",
    response_model=RoleResponse,
    summary="获取角色详情",
    description="根据角色ID获取角色详细信息及权限"
)
async def get_role(
    role_id: int,
    current_user: User = Depends(PermissionChecker(["role:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    role = await user_service.get_role(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色不存在"
        )

    permissions = await user_service.get_role_permissions(role_id)
    role_dict = role.__dict__.copy()
    role_dict["permissions"] = permissions

    return RoleResponse.model_validate(role_dict)


@role_router.post(
    "",
    response_model=RoleResponse,
    summary="创建角色",
    description="创建新角色，支持同时分配权限"
)
async def create_role(
    role_data: RoleCreate,
    current_user: User = Depends(PermissionChecker(["role:create"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    role = await user_service.create_role(role_data)

    permissions = await user_service.get_role_permissions(role.id)
    role_dict = role.__dict__.copy()
    role_dict["permissions"] = permissions

    return RoleResponse.model_validate(role_dict)


@role_router.put(
    "/{role_id}",
    response_model=RoleResponse,
    summary="更新角色",
    description="更新角色信息，支持修改权限"
)
async def update_role(
    role_id: int,
    role_data: RoleUpdate,
    current_user: User = Depends(PermissionChecker(["role:edit"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    role = await user_service.update_role(role_id, role_data)

    permissions = await user_service.get_role_permissions(role_id)
    role_dict = role.__dict__.copy()
    role_dict["permissions"] = permissions

    return RoleResponse.model_validate(role_dict)


@role_router.delete(
    "/{role_id}",
    summary="删除角色",
    description="删除指定角色，已被用户使用的角色无法删除"
)
async def delete_role(
    role_id: int,
    current_user: User = Depends(PermissionChecker(["role:delete"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    success = await user_service.delete_role(role_id)

    return {
        "message": "删除成功" if success else "删除失败",
        "code": status.HTTP_200_OK,
        "success": success
    }


@role_router.get(
    "/{role_id}/permissions",
    summary="获取角色权限列表",
    description="获取指定角色的所有权限"
)
async def get_role_permissions(
    role_id: int,
    current_user: User = Depends(PermissionChecker(["role:view"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    role = await user_service.get_role(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色不存在"
        )

    permissions = await user_service.get_role_permissions(role_id)

    return {
        "role_id": role_id,
        "role_name": role.name,
        "permissions": permissions,
        "code": status.HTTP_200_OK
    }


@role_router.put(
    "/{role_id}/permissions",
    response_model=RoleResponse,
    summary="更新角色权限",
    description="更新指定角色的权限列表，覆盖原有权限"
)
async def update_role_permissions(
    role_id: int,
    permissions: List[str] = Body(..., description="权限列表"),
    current_user: User = Depends(PermissionChecker(["role:edit"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    role = await user_service.update_role_permissions(role_id, permissions)

    permissions = await user_service.get_role_permissions(role_id)
    role_dict = role.__dict__.copy()
    role_dict["permissions"] = permissions

    return RoleResponse.model_validate(role_dict)


@dept_router.get(
    "",
    response_model=List[DepartmentResponse],
    summary="获取部门列表",
    description="获取所有部门列表"
)
async def get_departments(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    departments = await user_service.get_department_list()
    return [DepartmentResponse.model_validate(dept) for dept in departments]


@dept_router.get(
    "/{dept_id}",
    response_model=DepartmentResponse,
    summary="获取部门详情",
    description="根据部门ID获取部门详细信息"
)
async def get_department(
    dept_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    dept = await user_service.get_department(dept_id)
    if not dept:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="部门不存在"
        )
    return DepartmentResponse.model_validate(dept)


@dept_router.post(
    "",
    response_model=DepartmentResponse,
    summary="创建部门",
    description="创建新部门"
)
async def create_department(
    dept_data: DepartmentCreate,
    current_user: User = Depends(PermissionChecker(["department:create"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    dept = await user_service.create_department(dept_data)
    return DepartmentResponse.model_validate(dept)


@dept_router.put(
    "/{dept_id}",
    response_model=DepartmentResponse,
    summary="更新部门",
    description="更新部门信息"
)
async def update_department(
    dept_id: int,
    dept_data: DepartmentUpdate,
    current_user: User = Depends(PermissionChecker(["department:edit"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    dept = await user_service.update_department(dept_id, dept_data)
    return DepartmentResponse.model_validate(dept)


@dept_router.delete(
    "/{dept_id}",
    summary="删除部门",
    description="删除指定部门，有法官的部门无法删除"
)
async def delete_department(
    dept_id: int,
    current_user: User = Depends(PermissionChecker(["department:delete"])),
    db: AsyncSession = Depends(get_db)
):
    user_service = UserService(db)
    success = await user_service.delete_department(dept_id)

    return {
        "message": "删除成功" if success else "删除失败",
        "code": status.HTTP_200_OK,
        "success": success
    }


router.include_router(role_router)
router.include_router(dept_router)
