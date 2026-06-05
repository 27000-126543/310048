from typing import Optional
from fastapi import APIRouter, Depends, Request, status, Body
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.user import (
    UserLogin, TokenResponse, TokenRefresh, UserResponse
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["认证"])


def get_client_ip(request: Request) -> Optional[str]:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="用户登录",
    description="使用用户名或邮箱登录，获取访问令牌"
)
async def login(
    login_data: UserLogin,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    client_ip = get_client_ip(request)
    return await auth_service.login(login_data, client_ip)


@router.post(
    "/login/form",
    response_model=TokenResponse,
    summary="用户登录(表单)",
    description="OAuth2兼容的表单登录方式"
)
async def login_form(
    form_data: OAuth2PasswordRequestForm = Depends(),
    request: Request = None,
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    login_data = UserLogin(
        username=form_data.username,
        password=form_data.password
    )
    client_ip = get_client_ip(request) if request else None
    return await auth_service.login(login_data, client_ip)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="刷新令牌",
    description="使用刷新令牌获取新的访问令牌"
)
async def refresh_token(
    token_data: TokenRefresh,
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    return await auth_service.refresh_token(token_data.refresh_token)


@router.post(
    "/logout",
    summary="用户登出",
    description="退出当前登录状态"
)
async def logout(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    await auth_service.logout(current_user.id)
    return {
        "message": "登出成功",
        "code": status.HTTP_200_OK
    }


@router.get(
    "/me",
    response_model=UserResponse,
    summary="获取当前用户信息",
    description="获取当前登录用户的详细信息"
)
async def get_current_user_info(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    return await auth_service.get_current_user_info(current_user)


@router.post(
    "/change-password",
    summary="修改密码",
    description="修改当前用户的登录密码"
)
async def change_password(
    old_password: str = Body(..., description="原密码"),
    new_password: str = Body(..., description="新密码"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    success = await auth_service.change_password(
        user_id=current_user.id,
        old_password=old_password,
        new_password=new_password
    )
    return {
        "message": "密码修改成功" if success else "密码修改失败",
        "code": status.HTTP_200_OK,
        "success": success
    }


@router.get(
    "/permissions",
    summary="获取当前用户权限列表",
    description="获取当前登录用户拥有的所有权限"
)
async def get_user_permissions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    auth_service = AuthService(db)
    permissions = await auth_service.get_user_permissions(current_user.id)
    return {
        "permissions": permissions,
        "code": status.HTTP_200_OK
    }
