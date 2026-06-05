from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.user import User
from app.schemas.judgment import (
    CasePrecedentCreate, CasePrecedentUpdate, CasePrecedentResponse, CasePrecedentListResponse,
    CaseSimilarityQuery, CaseSimilarityResponse, CaseSimilarityResult
)
from app.services.judgment_service import CasePrecedentService

router = APIRouter(prefix="/case-precedents", tags=["case-precedents"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


async def get_case_precedent_service(db: AsyncSession = Depends(get_db)) -> CasePrecedentService:
    return CasePrecedentService(db)


@router.post("", response_model=CasePrecedentResponse, status_code=201)
async def create_case_precedent(
    request: CasePrecedentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CasePrecedentService = Depends(get_case_precedent_service)
):
    try:
        precedent = await service.create(request)
        await db.commit()
        await db.refresh(precedent)
        return CasePrecedentResponse.model_validate(precedent)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建类案失败: {str(e)}")


@router.put("/{precedent_id}", response_model=CasePrecedentResponse)
async def update_case_precedent(
    precedent_id: int,
    request: CasePrecedentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CasePrecedentService = Depends(get_case_precedent_service)
):
    precedent = await service.get_by_id(precedent_id)
    if not precedent:
        raise HTTPException(status_code=404, detail="类案不存在")
    
    try:
        updated = await service.update(precedent_id, request)
        await db.commit()
        await db.refresh(updated)
        return CasePrecedentResponse.model_validate(updated)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新类案失败: {str(e)}")


@router.delete("/{precedent_id}", status_code=204)
async def delete_case_precedent(
    precedent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CasePrecedentService = Depends(get_case_precedent_service)
):
    precedent = await service.get_by_id(precedent_id)
    if not precedent:
        raise HTTPException(status_code=404, detail="类案不存在")
    
    try:
        success = await service.delete(precedent_id)
        if not success:
            raise HTTPException(status_code=404, detail="类案不存在")
        await db.commit()
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"删除类案失败: {str(e)}")


@router.get("", response_model=CasePrecedentListResponse)
async def get_case_precedents(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    case_type: Optional[str] = Query(None, description="案件类型"),
    court_level: Optional[str] = Query(None, description="法院层级"),
    is_guidance_case: Optional[bool] = Query(None, description="是否指导性案例"),
    is_typical_case: Optional[bool] = Query(None, description="是否典型案例"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    db: AsyncSession = Depends(get_db),
    service: CasePrecedentService = Depends(get_case_precedent_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_list(
        skip=skip,
        limit=page_size,
        case_type=case_type,
        court_level=court_level,
        is_guidance_case=is_guidance_case,
        is_typical_case=is_typical_case,
        keyword=keyword
    )
    
    response_items = [CasePrecedentResponse.model_validate(item) for item in items]
    
    return CasePrecedentListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/{precedent_id}", response_model=CasePrecedentResponse)
async def get_case_precedent(
    precedent_id: int,
    db: AsyncSession = Depends(get_db),
    service: CasePrecedentService = Depends(get_case_precedent_service)
):
    precedent = await service.get_by_id(precedent_id)
    if not precedent:
        raise HTTPException(status_code=404, detail="类案不存在")
    return CasePrecedentResponse.model_validate(precedent)


@router.post("/similarity-search", response_model=CaseSimilarityResponse)
async def search_similar_cases(
    query: CaseSimilarityQuery,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: CasePrecedentService = Depends(get_case_precedent_service)
):
    try:
        results = await service.find_similar(query)
        
        for result in results:
            precedent = await service.get_by_id(result.case_precedent_id)
            if precedent:
                result.case_precedent = CasePrecedentResponse.model_validate(precedent)
        
        return CaseSimilarityResponse(
            query=query,
            total_matches=len(results),
            results=results
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"类案相似度查询失败: {str(e)}")
