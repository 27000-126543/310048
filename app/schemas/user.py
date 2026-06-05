from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, EmailStr, Field, ConfigDict


class RoleBase(BaseModel):
    name: str = Field(..., max_length=50)
    display_name: str = Field(..., max_length=100)
    description: Optional[str] = None
    is_active: bool = True


class RoleCreate(RoleBase):
    permissions: Optional[List[str]] = None


class RoleUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=50)
    display_name: Optional[str] = Field(None, max_length=100)
    description: Optional[str] = None
    is_active: Optional[bool] = None
    permissions: Optional[List[str]] = None


class RoleResponse(RoleBase):
    id: int
    created_at: datetime
    updated_at: datetime
    permissions: List[str] = []

    model_config = ConfigDict(from_attributes=True)


class RolePermissionBase(BaseModel):
    role_id: int
    permission: str


class RolePermissionResponse(RolePermissionBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DepartmentBase(BaseModel):
    name: str = Field(..., max_length=100)
    code: str = Field(..., max_length=20)
    parent_id: Optional[int] = None
    description: Optional[str] = None
    is_active: bool = True


class DepartmentCreate(DepartmentBase):
    pass


class DepartmentUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    code: Optional[str] = Field(None, max_length=20)
    parent_id: Optional[int] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None


class DepartmentResponse(DepartmentBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class JudgeBase(BaseModel):
    employee_number: str = Field(..., max_length=20)
    department_id: int
    position: Optional[str] = Field(None, max_length=100)
    rank: Optional[str] = Field(None, max_length=50)
    specialties: Optional[List[str]] = None
    case_types: Optional[List[str]] = None
    allocation_weight: float = 1.0
    max_load: int = 30
    is_active: bool = True


class JudgeCreate(JudgeBase):
    user_id: int
    historical_case_count: Optional[int] = 0
    average_closure_days: Optional[float] = 90.0
    appeal_reversal_rate: Optional[float] = 0.0
    mediation_rate: Optional[float] = 0.0


class JudgeUpdate(BaseModel):
    employee_number: Optional[str] = Field(None, max_length=20)
    department_id: Optional[int] = None
    position: Optional[str] = Field(None, max_length=100)
    rank: Optional[str] = Field(None, max_length=50)
    specialties: Optional[List[str]] = None
    case_types: Optional[List[str]] = None
    allocation_weight: Optional[float] = None
    max_load: Optional[int] = None
    is_active: Optional[bool] = None


class JudgeResponse(JudgeBase):
    id: int
    user_id: int
    historical_case_count: int
    average_closure_days: float
    appeal_reversal_rate: float
    mediation_rate: float
    current_load: int
    performance_score: float
    created_at: datetime
    updated_at: datetime
    department: Optional[DepartmentResponse] = None

    model_config = ConfigDict(from_attributes=True)


class JudgePerformanceBase(BaseModel):
    judge_id: int
    period_type: str = Field(..., max_length=20)
    period_start: datetime
    period_end: datetime
    total_cases: int = 0
    closed_cases: int = 0
    closure_rate: float = 0.0
    within_limit_rate: float = 0.0
    mediation_rate: float = 0.0
    average_days: float = 0.0
    appeal_count: int = 0
    appeal_reversal_count: int = 0
    appeal_reversal_rate: float = 0.0
    case_backlog: int = 0
    backlog_ratio: float = 0.0
    department_avg_backlog: float = 0.0


class JudgePerformanceResponse(JudgePerformanceBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UserRoleBase(BaseModel):
    user_id: int
    role_id: int


class UserRoleResponse(UserRoleBase):
    id: int
    assigned_at: datetime
    assigned_by: Optional[int] = None
    role: Optional[RoleResponse] = None

    model_config = ConfigDict(from_attributes=True)


class UserBase(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr
    phone: Optional[str] = Field(None, max_length=20)
    full_name: str = Field(..., max_length=100)
    id_card: Optional[str] = Field(None, max_length=18)
    avatar: Optional[str] = None
    is_active: bool = True


class UserCreate(UserBase):
    password: str = Field(..., min_length=6, max_length=128)
    role_ids: Optional[List[int]] = None


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, max_length=20)
    full_name: Optional[str] = Field(None, max_length=100)
    id_card: Optional[str] = Field(None, max_length=18)
    avatar: Optional[str] = None
    is_active: Optional[bool] = None
    is_verified: Optional[bool] = None
    password: Optional[str] = Field(None, min_length=6, max_length=128)
    role_ids: Optional[List[int]] = None


class UserLogin(BaseModel):
    username: str
    password: str


class TokenBase(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenResponse(TokenBase):
    refresh_token: Optional[str] = None
    expires_in: int


class TokenRefresh(BaseModel):
    refresh_token: str


class UserResponse(UserBase):
    id: int
    is_verified: bool
    last_login_at: Optional[datetime] = None
    last_login_ip: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    roles: List[UserRoleResponse] = []
    role_names: List[str] = []
    judge_profile: Optional[JudgeResponse] = None

    model_config = ConfigDict(from_attributes=True)


class UserListResponse(BaseModel):
    total: int
    items: List[UserResponse]
    page: int
    page_size: int


class JudgeListResponse(BaseModel):
    total: int
    items: List[JudgeResponse]
    page: int
    page_size: int


class RoleListResponse(BaseModel):
    total: int
    items: List[RoleResponse]
    page: int
    page_size: int


class JudgeLoadResponse(BaseModel):
    judge_id: int
    judge_name: str
    department: str
    current_load: int
    max_load: int
    load_ratio: float
    allocation_weight: float
    specialties: List[str] = []
