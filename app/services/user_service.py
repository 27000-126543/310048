from datetime import datetime
from typing import Optional, List, Tuple
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, delete, and_

from app.core.security import get_password_hash
from app.models.user import User, UserRole, Role, Judge, Department, JudgePerformance, RolePermission
from app.schemas.user import (
    UserCreate, UserUpdate, UserResponse, UserListResponse,
    JudgeCreate, JudgeUpdate, JudgeResponse, JudgeListResponse,
    RoleCreate, RoleUpdate, RoleResponse, RoleListResponse,
    DepartmentCreate, DepartmentUpdate, DepartmentResponse,
    JudgeLoadResponse
)


class UserService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_user(self, user_id: int) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_user_by_username(self, username: str) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.username == username)
        )
        return result.scalar_one_or_none()

    async def get_user_by_email(self, email: str) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.email == email)
        )
        return result.scalar_one_or_none()

    async def get_user_list(
        self,
        page: int = 1,
        page_size: int = 20,
        keyword: Optional[str] = None,
        is_active: Optional[bool] = None,
        role_id: Optional[int] = None
    ) -> Tuple[List[User], int]:
        query = select(User)

        if keyword:
            query = query.where(
                (User.username.contains(keyword)) |
                (User.email.contains(keyword)) |
                (User.full_name.contains(keyword))
            )

        if is_active is not None:
            query = query.where(User.is_active == is_active)

        if role_id:
            query = query.join(UserRole).where(UserRole.role_id == role_id)

        count_query = select(func.count()).select_from(query.subquery())
        total = await self.db.scalar(count_query)

        query = query.order_by(User.id.desc()).offset((page - 1) * page_size).limit(page_size)
        result = await self.db.execute(query)
        users = result.scalars().all()

        return list(users), total

    async def create_user(self, user_data: UserCreate, created_by: Optional[int] = None) -> User:
        existing_user = await self.get_user_by_username(user_data.username)
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="用户名已存在"
            )

        existing_email = await self.get_user_by_email(user_data.email)
        if existing_email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="邮箱已存在"
            )

        if user_data.phone:
            result = await self.db.execute(
                select(User).where(User.phone == user_data.phone)
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="手机号已存在"
                )

        if user_data.id_card:
            result = await self.db.execute(
                select(User).where(User.id_card == user_data.id_card)
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="身份证号已存在"
                )

        user = User(
            username=user_data.username,
            email=user_data.email,
            phone=user_data.phone,
            hashed_password=get_password_hash(user_data.password),
            full_name=user_data.full_name,
            id_card=user_data.id_card,
            avatar=user_data.avatar,
            is_active=user_data.is_active
        )

        self.db.add(user)
        await self.db.flush()

        if user_data.role_ids:
            for role_id in user_data.role_ids:
                result = await self.db.execute(
                    select(Role).where(Role.id == role_id)
                )
                role = result.scalar_one_or_none()
                if not role:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"角色ID {role_id} 不存在"
                    )

                user_role = UserRole(
                    user_id=user.id,
                    role_id=role_id,
                    assigned_by=created_by
                )
                self.db.add(user_role)

        await self.db.commit()
        await self.db.refresh(user)

        return user

    async def update_user(self, user_id: int, user_data: UserUpdate, updated_by: Optional[int] = None) -> User:
        user = await self.get_user(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        if user_data.email and user_data.email != user.email:
            existing_email = await self.get_user_by_email(user_data.email)
            if existing_email:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="邮箱已存在"
                )

        if user_data.phone and user_data.phone != user.phone:
            result = await self.db.execute(
                select(User).where(User.phone == user_data.phone)
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="手机号已存在"
                )

        if user_data.id_card and user_data.id_card != user.id_card:
            result = await self.db.execute(
                select(User).where(User.id_card == user_data.id_card)
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="身份证号已存在"
                )

        if user_data.email is not None:
            user.email = user_data.email
        if user_data.phone is not None:
            user.phone = user_data.phone
        if user_data.full_name is not None:
            user.full_name = user_data.full_name
        if user_data.id_card is not None:
            user.id_card = user_data.id_card
        if user_data.avatar is not None:
            user.avatar = user_data.avatar
        if user_data.is_active is not None:
            user.is_active = user_data.is_active
        if user_data.is_verified is not None:
            user.is_verified = user_data.is_verified
        if user_data.password is not None:
            user.hashed_password = get_password_hash(user_data.password)

        if user_data.role_ids is not None:
            await self.db.execute(
                delete(UserRole).where(UserRole.user_id == user_id)
            )

            for role_id in user_data.role_ids:
                result = await self.db.execute(
                    select(Role).where(Role.id == role_id)
                )
                role = result.scalar_one_or_none()
                if not role:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"角色ID {role_id} 不存在"
                    )

                user_role = UserRole(
                    user_id=user_id,
                    role_id=role_id,
                    assigned_by=updated_by
                )
                self.db.add(user_role)

        await self.db.commit()
        await self.db.refresh(user)

        return user

    async def delete_user(self, user_id: int) -> bool:
        user = await self.get_user(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        await self.db.execute(
            delete(UserRole).where(UserRole.user_id == user_id)
        )

        await self.db.delete(user)
        await self.db.commit()

        return True

    async def assign_roles(self, user_id: int, role_ids: List[int], assigned_by: Optional[int] = None) -> User:
        user = await self.get_user(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        await self.db.execute(
            delete(UserRole).where(UserRole.user_id == user_id)
        )

        for role_id in role_ids:
            result = await self.db.execute(
                select(Role).where(Role.id == role_id)
            )
            role = result.scalar_one_or_none()
            if not role:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"角色ID {role_id} 不存在"
                )

            user_role = UserRole(
                user_id=user_id,
                role_id=role_id,
                assigned_by=assigned_by
            )
            self.db.add(user_role)

        await self.db.commit()
        await self.db.refresh(user)

        return user

    async def get_judge(self, judge_id: int) -> Optional[Judge]:
        result = await self.db.execute(
            select(Judge).where(Judge.id == judge_id)
        )
        return result.scalar_one_or_none()

    async def get_judge_by_user_id(self, user_id: int) -> Optional[Judge]:
        result = await self.db.execute(
            select(Judge).where(Judge.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_judge_list(
        self,
        page: int = 1,
        page_size: int = 20,
        keyword: Optional[str] = None,
        department_id: Optional[int] = None,
        specialty: Optional[str] = None,
        is_active: Optional[bool] = None
    ) -> Tuple[List[Judge], int]:
        query = select(Judge).join(User)

        if keyword:
            query = query.where(
                (Judge.employee_number.contains(keyword)) |
                (User.full_name.contains(keyword))
            )

        if department_id:
            query = query.where(Judge.department_id == department_id)

        if specialty:
            query = query.where(Judge.specialties.contains([specialty]))

        if is_active is not None:
            query = query.where(Judge.is_active == is_active)

        count_query = select(func.count()).select_from(query.subquery())
        total = await self.db.scalar(count_query)

        query = query.order_by(Judge.id.desc()).offset((page - 1) * page_size).limit(page_size)
        result = await self.db.execute(query)
        judges = result.scalars().all()

        return list(judges), total

    async def create_judge(self, judge_data: JudgeCreate) -> Judge:
        user = await self.get_user(judge_data.user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        existing_judge = await self.get_judge_by_user_id(judge_data.user_id)
        if existing_judge:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="该用户已是法官"
            )

        result = await self.db.execute(
            select(Judge).where(Judge.employee_number == judge_data.employee_number)
        )
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="法官编号已存在"
            )

        judge = Judge(
            user_id=judge_data.user_id,
            employee_number=judge_data.employee_number,
            department_id=judge_data.department_id,
            position=judge_data.position,
            rank=judge_data.rank,
            specialties=judge_data.specialties,
            case_types=judge_data.case_types,
            allocation_weight=judge_data.allocation_weight,
            historical_case_count=judge_data.historical_case_count,
            average_closure_days=judge_data.average_closure_days,
            appeal_reversal_rate=judge_data.appeal_reversal_rate,
            mediation_rate=judge_data.mediation_rate,
            max_load=judge_data.max_load,
            is_active=judge_data.is_active
        )

        self.db.add(judge)
        await self.db.commit()
        await self.db.refresh(judge)

        return judge

    async def update_judge(self, judge_id: int, judge_data: JudgeUpdate) -> Judge:
        judge = await self.get_judge(judge_id)
        if not judge:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="法官不存在"
            )

        if judge_data.employee_number and judge_data.employee_number != judge.employee_number:
            result = await self.db.execute(
                select(Judge).where(Judge.employee_number == judge_data.employee_number)
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="法官编号已存在"
                )

        if judge_data.employee_number is not None:
            judge.employee_number = judge_data.employee_number
        if judge_data.department_id is not None:
            judge.department_id = judge_data.department_id
        if judge_data.position is not None:
            judge.position = judge_data.position
        if judge_data.rank is not None:
            judge.rank = judge_data.rank
        if judge_data.specialties is not None:
            judge.specialties = judge_data.specialties
        if judge_data.case_types is not None:
            judge.case_types = judge_data.case_types
        if judge_data.allocation_weight is not None:
            judge.allocation_weight = judge_data.allocation_weight
        if judge_data.max_load is not None:
            judge.max_load = judge_data.max_load
        if judge_data.is_active is not None:
            judge.is_active = judge_data.is_active

        await self.db.commit()
        await self.db.refresh(judge)

        return judge

    async def delete_judge(self, judge_id: int) -> bool:
        judge = await self.get_judge(judge_id)
        if not judge:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="法官不存在"
            )

        await self.db.delete(judge)
        await self.db.commit()

        return True

    async def update_judge_specialties(self, judge_id: int, specialties: List[str]) -> Judge:
        judge = await self.get_judge(judge_id)
        if not judge:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="法官不存在"
            )

        judge.specialties = specialties
        await self.db.commit()
        await self.db.refresh(judge)

        return judge

    async def get_judge_load(self, judge_id: int) -> JudgeLoadResponse:
        judge = await self.get_judge(judge_id)
        if not judge:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="法官不存在"
            )

        load_ratio = judge.current_load / judge.max_load if judge.max_load > 0 else 0

        return JudgeLoadResponse(
            judge_id=judge.id,
            judge_name=judge.user.full_name if judge.user else "",
            department=judge.department.name if judge.department else "",
            current_load=judge.current_load,
            max_load=judge.max_load,
            load_ratio=round(load_ratio, 2),
            allocation_weight=judge.allocation_weight,
            specialties=judge.specialties or []
        )

    async def get_all_judges_load(
        self,
        department_id: Optional[int] = None,
        min_load_ratio: Optional[float] = None
    ) -> List[JudgeLoadResponse]:
        query = select(Judge)

        if department_id:
            query = query.where(Judge.department_id == department_id)

        result = await self.db.execute(query)
        judges = result.scalars().all()

        load_responses = []
        for judge in judges:
            load_ratio = judge.current_load / judge.max_load if judge.max_load > 0 else 0

            if min_load_ratio is not None and load_ratio < min_load_ratio:
                continue

            load_responses.append(
                JudgeLoadResponse(
                    judge_id=judge.id,
                    judge_name=judge.user.full_name if judge.user else "",
                    department=judge.department.name if judge.department else "",
                    current_load=judge.current_load,
                    max_load=judge.max_load,
                    load_ratio=round(load_ratio, 2),
                    allocation_weight=judge.allocation_weight,
                    specialties=judge.specialties or []
                )
            )

        return load_responses

    async def get_role(self, role_id: int) -> Optional[Role]:
        result = await self.db.execute(
            select(Role).where(Role.id == role_id)
        )
        return result.scalar_one_or_none()

    async def get_role_by_name(self, name: str) -> Optional[Role]:
        result = await self.db.execute(
            select(Role).where(Role.name == name)
        )
        return result.scalar_one_or_none()

    async def get_role_list(
        self,
        page: int = 1,
        page_size: int = 100,
        is_active: Optional[bool] = None
    ) -> Tuple[List[Role], int]:
        query = select(Role)

        if is_active is not None:
            query = query.where(Role.is_active == is_active)

        count_query = select(func.count()).select_from(query.subquery())
        total = await self.db.scalar(count_query)

        query = query.order_by(Role.id).offset((page - 1) * page_size).limit(page_size)
        result = await self.db.execute(query)
        roles = result.scalars().all()

        return list(roles), total

    async def create_role(self, role_data: RoleCreate) -> Role:
        existing_role = await self.get_role_by_name(role_data.name)
        if existing_role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="角色名称已存在"
            )

        role = Role(
            name=role_data.name,
            display_name=role_data.display_name,
            description=role_data.description,
            is_active=role_data.is_active
        )

        self.db.add(role)
        await self.db.flush()

        if role_data.permissions:
            for permission in role_data.permissions:
                role_permission = RolePermission(
                    role_id=role.id,
                    permission=permission
                )
                self.db.add(role_permission)

        await self.db.commit()
        await self.db.refresh(role)

        return role

    async def update_role(self, role_id: int, role_data: RoleUpdate) -> Role:
        role = await self.get_role(role_id)
        if not role:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="角色不存在"
            )

        if role_data.name and role_data.name != role.name:
            existing_role = await self.get_role_by_name(role_data.name)
            if existing_role:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="角色名称已存在"
                )

        if role_data.name is not None:
            role.name = role_data.name
        if role_data.display_name is not None:
            role.display_name = role_data.display_name
        if role_data.description is not None:
            role.description = role_data.description
        if role_data.is_active is not None:
            role.is_active = role_data.is_active

        if role_data.permissions is not None:
            await self.db.execute(
                delete(RolePermission).where(RolePermission.role_id == role_id)
            )

            for permission in role_data.permissions:
                role_permission = RolePermission(
                    role_id=role_id,
                    permission=permission
                )
                self.db.add(role_permission)

        await self.db.commit()
        await self.db.refresh(role)

        return role

    async def delete_role(self, role_id: int) -> bool:
        role = await self.get_role(role_id)
        if not role:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="角色不存在"
            )

        result = await self.db.execute(
            select(UserRole).where(UserRole.role_id == role_id)
        )
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="该角色已被用户使用，无法删除"
            )

        await self.db.execute(
            delete(RolePermission).where(RolePermission.role_id == role_id)
        )

        await self.db.delete(role)
        await self.db.commit()

        return True

    async def get_role_permissions(self, role_id: int) -> List[str]:
        result = await self.db.execute(
            select(RolePermission.permission).where(RolePermission.role_id == role_id)
        )
        return [row[0] for row in result.fetchall()]

    async def update_role_permissions(self, role_id: int, permissions: List[str]) -> Role:
        role = await self.get_role(role_id)
        if not role:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="角色不存在"
            )

        await self.db.execute(
            delete(RolePermission).where(RolePermission.role_id == role_id)
        )

        for permission in permissions:
            role_permission = RolePermission(
                role_id=role_id,
                permission=permission
            )
            self.db.add(role_permission)

        await self.db.commit()
        await self.db.refresh(role)

        return role

    async def get_department(self, department_id: int) -> Optional[Department]:
        result = await self.db.execute(
            select(Department).where(Department.id == department_id)
        )
        return result.scalar_one_or_none()

    async def get_department_list(self) -> List[Department]:
        result = await self.db.execute(
            select(Department).where(Department.is_active == True).order_by(Department.id)
        )
        return list(result.scalars().all())

    async def create_department(self, dept_data: DepartmentCreate) -> Department:
        result = await self.db.execute(
            select(Department).where(Department.code == dept_data.code)
        )
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="部门编码已存在"
            )

        dept = Department(
            name=dept_data.name,
            code=dept_data.code,
            parent_id=dept_data.parent_id,
            description=dept_data.description,
            is_active=dept_data.is_active
        )

        self.db.add(dept)
        await self.db.commit()
        await self.db.refresh(dept)

        return dept

    async def update_department(self, dept_id: int, dept_data: DepartmentUpdate) -> Department:
        dept = await self.get_department(dept_id)
        if not dept:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="部门不存在"
            )

        if dept_data.code and dept_data.code != dept.code:
            result = await self.db.execute(
                select(Department).where(Department.code == dept_data.code)
            )
            if result.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="部门编码已存在"
                )

        if dept_data.name is not None:
            dept.name = dept_data.name
        if dept_data.code is not None:
            dept.code = dept_data.code
        if dept_data.parent_id is not None:
            dept.parent_id = dept_data.parent_id
        if dept_data.description is not None:
            dept.description = dept_data.description
        if dept_data.is_active is not None:
            dept.is_active = dept_data.is_active

        await self.db.commit()
        await self.db.refresh(dept)

        return dept

    async def delete_department(self, dept_id: int) -> bool:
        dept = await self.get_department(dept_id)
        if not dept:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="部门不存在"
            )

        result = await self.db.execute(
            select(Judge).where(Judge.department_id == dept_id)
        )
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="该部门下有法官，无法删除"
            )

        await self.db.delete(dept)
        await self.db.commit()

        return True
