from datetime import datetime, timedelta
from typing import Optional, Tuple
from jose import JWTError, jwt
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import verify_password, get_password_hash, create_access_token
from app.models.user import User, UserRole, RolePermission
from app.schemas.user import UserLogin, TokenResponse, UserResponse


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def authenticate_user(self, username: str, password: str) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.username == username).options(selectinload(User.roles).selectinload(UserRole.role))
        )
        user = result.scalar_one_or_none()

        if not user:
            result = await self.db.execute(
                select(User).where(User.email == username).options(selectinload(User.roles).selectinload(UserRole.role))
            )
            user = result.scalar_one_or_none()

        if not user or not verify_password(password, user.hashed_password):
            return None

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="用户账号已被禁用"
            )

        return user

    async def login(self, login_data: UserLogin, client_ip: Optional[str] = None) -> TokenResponse:
        user = await self.authenticate_user(login_data.username, login_data.password)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="用户名或密码错误",
                headers={"WWW-Authenticate": "Bearer"},
            )

        user.last_login_at = datetime.utcnow()
        if client_ip:
            user.last_login_ip = client_ip
        await self.db.commit()

        role_ids = [ur.role_id for ur in user.roles]
        permissions = []
        if role_ids:
            result = await self.db.execute(
                select(RolePermission.permission).where(
                    RolePermission.role_id.in_(role_ids)
                )
            )
            permissions = [row[0] for row in result.fetchall()]

        additional_claims = {
            "roles": [ur.role.name for ur in user.roles],
            "permissions": permissions,
            "full_name": user.full_name
        }

        access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
        access_token = create_access_token(
            subject=str(user.id),
            expires_delta=access_token_expires,
            additional_claims=additional_claims
        )

        refresh_token = self._create_refresh_token(user.id)

        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        )

    def _create_refresh_token(self, user_id: int) -> str:
        expire = datetime.utcnow() + timedelta(days=7)
        claims = {
            "sub": str(user_id),
            "exp": expire,
            "type": "refresh"
        }
        return jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

    async def refresh_token(self, refresh_token: str) -> TokenResponse:
        credentials_exception = HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无效的刷新令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )

        try:
            payload = jwt.decode(refresh_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            user_id: str = payload.get("sub")
            token_type: str = payload.get("type")

            if user_id is None or token_type != "refresh":
                raise credentials_exception
        except JWTError:
            raise credentials_exception

        result = await self.db.execute(
            select(User).where(User.id == int(user_id))
        )
        user = result.scalar_one_or_none()

        if user is None or not user.is_active:
            raise credentials_exception

        role_ids = [ur.role_id for ur in user.roles]
        permissions = []
        if role_ids:
            result = await self.db.execute(
                select(RolePermission.permission).where(
                    RolePermission.role_id.in_(role_ids)
                )
            )
            permissions = [row[0] for row in result.fetchall()]

        additional_claims = {
            "roles": [ur.role.name for ur in user.roles],
            "permissions": permissions,
            "full_name": user.full_name
        }

        access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
        access_token = create_access_token(
            subject=str(user.id),
            expires_delta=access_token_expires,
            additional_claims=additional_claims
        )

        new_refresh_token = self._create_refresh_token(user.id)

        return TokenResponse(
            access_token=access_token,
            refresh_token=new_refresh_token,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        )

    async def logout(self, user_id: int) -> None:
        pass

    async def change_password(
        self,
        user_id: int,
        old_password: str,
        new_password: str
    ) -> bool:
        result = await self.db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        if not verify_password(old_password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="原密码错误"
            )

        if len(new_password) < 6:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新密码长度不能少于6位"
            )

        user.hashed_password = get_password_hash(new_password)
        await self.db.commit()

        return True

    async def reset_password(self, user_id: int, new_password: str) -> bool:
        result = await self.db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        if len(new_password) < 6:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新密码长度不能少于6位"
            )

        user.hashed_password = get_password_hash(new_password)
        await self.db.commit()

        return True

    async def get_user_permissions(self, user_id: int) -> list:
        result = await self.db.execute(
            select(UserRole).where(UserRole.user_id == user_id)
        )
        user_roles = result.scalars().all()

        role_ids = [ur.role_id for ur in user_roles]
        if not role_ids:
            return []

        result = await self.db.execute(
            select(RolePermission.permission).where(
                RolePermission.role_id.in_(role_ids)
            )
        )
        permissions = [row[0] for row in result.fetchall()]

        return list(set(permissions))

    async def check_permission(self, user_id: int, required_permission: str) -> bool:
        permissions = await self.get_user_permissions(user_id)
        return required_permission in permissions

    async def check_role(self, user_id: int, required_role: str) -> bool:
        result = await self.db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()

        if not user:
            return False

        user_roles = [ur.role.name for ur in user.roles]
        return required_role in user_roles

    async def get_current_user_info(self, user: User) -> UserResponse:
        await self.db.refresh(user)
        return UserResponse.model_validate(user)
